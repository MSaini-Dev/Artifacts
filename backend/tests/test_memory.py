import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import backend.memory.index as memory_index
from backend.memory.extractor import ExtractionResult, FactExtractor
from backend.memory.mcp_server import create_server
from backend.memory.models import Conversation, Fact, Message
from backend.memory.provider import MemoryProvider
from backend.memory.vault import ObsidianVault


def _fact(
    *,
    title="Project direction",
    content="Arya uses an Obsidian vault for long-term memory.",
    confidence=0.9,
):
    return Fact(
        category="project",
        title=title,
        content=content,
        source_conversation="test-conversation",
        source_date=None,
        confidence=confidence,
    )


def _use_deterministic_embeddings(monkeypatch):
    monkeypatch.setattr(
        memory_index,
        "embed_batch",
        lambda texts: [[1.0, 0.0] for _ in texts],
    )
    monkeypatch.setattr(memory_index, "embed", lambda _query: [1.0, 0.0])


def test_consolidate_refreshes_vault_index_and_rebuilds_search_index(
    tmp_path, monkeypatch
):
    _use_deterministic_embeddings(monkeypatch)
    provider = MemoryProvider(tmp_path / "vault")
    provider.vault.write_fact(_fact())

    assert provider.consolidate() == 1
    assert "[[Projects/project-direction|Project direction]]" in (
        provider.vault.index_path.read_text(encoding="utf-8")
    )
    assert len(provider.search("Obsidian memory")) == 1


def test_vault_supersedes_existing_fact_and_rejects_sensitive_data(tmp_path):
    vault = ObsidianVault(tmp_path / "AryaMemory")
    _, path = vault.write_fact(_fact())

    updated = _fact(content="Arya stores durable facts in Markdown notes.")
    action, updated_path = vault.write_fact(updated)

    assert action == "superseded"
    assert path == updated_path
    note = path.read_text(encoding="utf-8")
    assert "Arya stores durable facts in Markdown notes." in note
    assert "Arya uses an Obsidian vault for long-term memory." in note

    with pytest.raises(ValueError, match="Sensitive personal data"):
        vault.write_fact(_fact(content="My bank account balance is confidential."))


def test_review_approval_promotes_pending_fact(tmp_path):
    vault = ObsidianVault(tmp_path / "AryaMemory")
    review_path = vault.queue_review(_fact(confidence=0.5))

    assert len(vault.list_review()) == 1
    action, note_path = vault.approve_review(review_path.stem)

    assert action == "created"
    assert note_path.is_file()
    assert not review_path.exists()
    assert vault.list_review() == []


def test_import_deduplicates_conversations_without_reextracting(
    tmp_path, monkeypatch
):
    _use_deterministic_embeddings(monkeypatch)
    source = tmp_path / "conversation.txt"
    source.write_text(
        "User: I am building Arya.\nAssistant: It uses memory.",
        encoding="utf-8",
    )
    provider = MemoryProvider(tmp_path / "vault")
    fake_extractor = Mock()
    fake_extractor.extract.return_value = ExtractionResult([_fact()])
    fake_extractor.is_high_confidence.return_value = True
    provider.extractor = fake_extractor

    first = provider.import_path(source)
    second = provider.import_path(source)

    assert first["saved"] == 1
    assert second["skipped"] == 1
    fake_extractor.extract.assert_called_once()


def test_extractor_blocks_sensitive_conversation_before_brain_call(monkeypatch):
    extractor = FactExtractor()
    brain = Mock(side_effect=AssertionError("Brain should not be called"))
    monkeypatch.setattr("backend.memory.extractor.brain", brain)
    conversation = Conversation(
        conversation_id="private",
        source="test",
        title="Health details",
        created_at=None,
        messages=[Message("user", "I was diagnosed with diabetes.")],
    )

    result = extractor.extract(conversation)

    assert result == ExtractionResult([], "sensitive_personal_data_detected")
    brain.assert_not_called()


def test_mcp_server_registers_scoped_memory_tools():
    server = create_server(SimpleNamespace())

    tools = asyncio.run(server.get_tools())

    assert set(tools) == {"search_memory", "read_note", "add_fact"}


def test_chatgpt_export_fixture_imports_and_recalls_realistic_preference(tmp_path, monkeypatch):
    _use_deterministic_embeddings(monkeypatch)
    provider = MemoryProvider(tmp_path / "memory-vault")
    provider.extractor = Mock()
    provider.extractor.extract.return_value = ExtractionResult([_fact(
        title="Weekly report preference",
        content="Weekly status reports should be concise and use CSV tables.",
        confidence=0.95,
    )])
    provider.extractor.is_high_confidence.return_value = True
    fixture = provider.import_path(
        Path(__file__).parent / "data" / "chatgpt_conversations_sample.json"
    )

    hits = provider.prefetch(
        "How should weekly status reports be formatted?",
        token_budget=480,
    )
    rendered = "\n".join(hit.format() for hit in hits)

    assert fixture["conversations"] == 1
    assert fixture["saved"] >= 1
    assert "CSV tables" in rendered
