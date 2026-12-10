from backend.agent.brain_langchain.api_manager.api_caller import find_best_api
from backend.agent.brain_langchain.api_manager.db_updater import (
    init_database,
    model_generator,
    provider_generator,
)


def test_find_best_api_skips_models_with_insufficient_configured_context(tmp_path, monkeypatch):
    database = str(tmp_path / "context-window.db")
    init_database(database)
    provider_generator(
        "https://provider.test/v1/chat/completions",
        "testprovider",
        database,
    )
    model_generator(
        provider_name="testprovider",
        model_name="small-context-model",
        context_window=256,
        file_path=database,
    )
    monkeypatch.setenv("LLM_API_KEY_TESTPROVIDER", "test-key")

    rejected = find_best_api(db_path=database, required_context_tokens=257)
    accepted = find_best_api(db_path=database, required_context_tokens=256)

    assert rejected["error_code"] == "context_window_exceeded"
    assert "context window" in rejected["error"].lower()
    assert accepted["model"] == "small-context-model"
    assert accepted["context_window"] == 256
