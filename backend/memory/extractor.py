"""Brain-backed extraction of durable, privacy-filtered memory facts."""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List

from backend.agent.brain_langchain.brain import brain
from backend.agent.brain_langchain.brain_types import MemoryItem
from backend.agent.permissions import redact_secrets
from backend.memory.models import FACT_CATEGORIES, Conversation, Fact
from backend.memory.safety import contains_sensitive_personal_data

logger = logging.getLogger(__name__)
CONFIDENCE_THRESHOLD = float(os.environ.get("ARYA_MEMORY_CONFIDENCE_THRESHOLD", "0.78"))
MAX_FACT_LENGTH = 1200

EXTRACTION_SYSTEM_PROMPT = """Extract only durable, useful facts from this conversation.
Return a JSON object with a `facts` array. Each fact must have:
`category` (project, preference, skill, decision, or experience),
`title`, `content`, `confidence` (0 to 1), and optional `related` (string array).
Do not include transient requests, guesses, secrets, credentials, or sensitive personal
data such as health information, finances, or government identifiers. Omit uncertain
or sensitive facts. Keep each fact concise and preserve its source meaning."""


@dataclass(frozen=True)
class ExtractionResult:
    facts: List[Fact]
    blocked_reason: str = ""


def _response_text(response: Any) -> str:
    if isinstance(response, str):
        return response
    if isinstance(response, dict):
        for key in ("content", "text", "response"):
            value = response.get(key)
            if isinstance(value, str):
                return value
    raise ValueError("Brain returned no text for memory extraction.")


def _parse_json(text: str) -> Dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end < start:
        raise ValueError("Memory extraction response is not a JSON object.")
    parsed = json.loads(cleaned[start:end + 1])
    if not isinstance(parsed, dict) or not isinstance(parsed.get("facts"), list):
        raise ValueError("Memory extraction response must contain a facts array.")
    return parsed


class FactExtractor:
    """Extract facts through Brain while applying deterministic storage safeguards."""

    def __init__(self, confidence_threshold: float = CONFIDENCE_THRESHOLD):
        if not 0.0 <= confidence_threshold <= 1.0:
            raise ValueError("confidence_threshold must be between 0 and 1.")
        self.confidence_threshold = confidence_threshold

    def extract(self, conversation: Conversation) -> ExtractionResult:
        redacted_text = str(redact_secrets(conversation.text))
        redacted_title = str(redact_secrets(conversation.title))
        if contains_sensitive_personal_data(redacted_text):
            return ExtractionResult([], "sensitive_personal_data_detected")
        if not redacted_text.strip():
            return ExtractionResult([], "empty_conversation")

        response = brain(
            user_prompt=(
                f"Conversation title: {redacted_title}\n"
                f"Conversation date: {conversation.created_at or 'unknown'}\n\n"
                f"Conversation:\n{redacted_text}"
            ),
            system_prompt=EXTRACTION_SYSTEM_PROMPT,
            temperature=0.1,
            max_tokens=1600,
        )
        if not isinstance(response, dict) or not response.get("api_success"):
            detail = response.get("error_message", "Brain extraction request failed") if isinstance(response, dict) else "Invalid Brain response"
            raise RuntimeError(detail)

        payload = _parse_json(_response_text(response.get("api_response")))
        facts = []
        for raw in payload["facts"]:
            if not isinstance(raw, dict):
                raise ValueError("Every extracted fact must be an object.")
            category = raw.get("category")
            title_value = raw.get("title")
            content_value = raw.get("content")
            if not isinstance(title_value, str) or not isinstance(content_value, str):
                raise ValueError("Extracted fact title and content must be strings.")
            title = str(redact_secrets(title_value)).strip()
            content = str(redact_secrets(content_value)).strip()
            if category not in FACT_CATEGORIES:
                raise ValueError(f"Unsupported memory fact category: {category!r}")
            if not title or not content:
                raise ValueError("Extracted facts require a title and content.")
            if len(content) > MAX_FACT_LENGTH:
                raise ValueError("Extracted fact exceeds the maximum content length.")
            if contains_sensitive_personal_data(f"{title}\n{content}"):
                logger.warning("Skipped a sensitive fact from conversation %s.", conversation.conversation_id)
                continue
            try:
                confidence = float(raw.get("confidence"))
            except (TypeError, ValueError) as exc:
                raise ValueError("Extracted fact confidence must be numeric.") from exc
            if not 0.0 <= confidence <= 1.0:
                raise ValueError("Extracted fact confidence must be between 0 and 1.")
            related = raw.get("related") or []
            if not isinstance(related, list) or not all(isinstance(item, str) for item in related):
                raise ValueError("Extracted fact related items must be strings.")
            related_items = [
                str(redact_secrets(item)).strip()
                for item in related
                if item.strip()
            ]
            if contains_sensitive_personal_data(" ".join(related_items)):
                logger.warning("Skipped a sensitive fact from conversation %s.", conversation.conversation_id)
                continue
            facts.append(Fact(
                category=category,
                title=title,
                content=content,
                source_conversation=conversation.conversation_id,
                source_date=conversation.created_at,
                confidence=confidence,
                related=related_items,
            ))
        return ExtractionResult(facts)

    def is_high_confidence(self, fact: Fact) -> bool:
        return fact.confidence >= self.confidence_threshold
