import base64

import pytest
from fastapi import HTTPException

from backend import playground
from backend.server import (
    PlaygroundTranscriptionRequest,
    PlaygroundTurnRequest,
    handle_playground_transcription,
    handle_playground_turn,
)
from google.genai._gaos.types.interactions.audiocontent import AudioContent
from google.genai._gaos.types.interactions.createmodelinteraction import (
    CreateModelInteraction,
)
from google.genai._gaos.types.interactions.textcontent import TextContent


def test_transcription_sends_inline_audio_to_gemini(monkeypatch):
    from google import genai

    calls = {}

    class FakeClient:
        class Interactions:
            def create(self, **kwargs):
                calls["interaction"] = kwargs
                return type("Response", (), {"output_text": "hello"})()

        def __init__(self):
            self.interactions = self.Interactions()

        def close(self):
            calls["closed"] = True

    monkeypatch.setattr(genai, "Client", FakeClient)
    assert playground._transcribe_audio(b"wav bytes", "audio/wav", ["en-US"]) == "hello"
    assert calls["interaction"]["input"][0].model_dump(exclude_none=True) == {
        "type": "audio",
        "data": base64.b64encode(b"wav bytes").decode("ascii"),
        "mime_type": "audio/wav",
    }
    assert calls["interaction"]["generation_config"] == {
        "transcription_config": {"language_codes": ["en-US"]}
    }
    assert calls["closed"] is True


def test_transcription_falls_back_when_dedicated_model_returns_empty(monkeypatch):
    from google import genai

    calls = []

    class FakeClient:
        class Interactions:
            def create(self, **kwargs):
                calls.append(kwargs)
                text = "" if len([item for item in calls if isinstance(item, dict)]) == 1 else "Hello from audio"
                return type("Response", (), {"output_text": text})()

        def __init__(self):
            self.interactions = self.Interactions()

        def close(self):
            calls.append(("closed", True))

    monkeypatch.setattr(genai, "Client", FakeClient)
    transcript = playground._transcribe_audio(b"webm bytes", "audio/webm", [])

    interactions = [item for item in calls if isinstance(item, dict)]
    assert transcript == "Hello from audio"
    assert interactions[0]["model"] == "gemini-3.5-transcribe"
    assert interactions[1]["model"] == "gemini-3.8-flash"
    assert isinstance(interactions[1]["input"][0], AudioContent)
    assert interactions[1]["input"][0].data == base64.b64encode(b"webm bytes").decode("ascii")
    assert isinstance(interactions[1]["input"][1], TextContent)
    assert "Transcribe only" in interactions[1]["input"][1].text


def test_transcription_reports_when_both_models_return_empty(monkeypatch):
    from google import genai

    class FakeClient:
        class Interactions:
            def create(self, **kwargs):
                return type("Response", (), {"output_text": ""})()

        def __init__(self):
            self.interactions = self.Interactions()

        def close(self):
            pass

    monkeypatch.setattr(genai, "Client", FakeClient)
    with pytest.raises(RuntimeError, match="Check that the recording contains audible speech"):
        playground._transcribe_audio(b"webm bytes", "audio/webm", [])


def test_playground_transcription_only_returns_text_without_reply(monkeypatch):
    seen = {}

    def transcribe(audio, mime_type, language_codes):
        seen.update(audio=audio, mime_type=mime_type, language_codes=language_codes)
        return "recognized words"

    monkeypatch.setattr(playground, "_transcribe_audio", transcribe)
    monkeypatch.setattr(
        playground,
        "_generate_reply",
        lambda *_args: (_ for _ in ()).throw(AssertionError("Must not generate a reply")),
    )

    result = playground.transcribe_playground_audio(
        base64.b64encode(b"webm audio").decode("ascii"),
        "audio/webm",
        ["en-US"],
    )

    assert result["transcript"] == "recognized words"
    assert result["transcription_ms"] >= 0
    assert seen == {
        "audio": b"webm audio",
        "mime_type": "audio/webm",
        "language_codes": ["en-US"],
    }


def test_audio_interaction_request_passes_gemini_sdk_validation():
    request = CreateModelInteraction.model_validate(
        {
            "model": "gemini-3.5-transcribe",
            "input": [
                AudioContent(
                    data=base64.b64encode(b"wav bytes").decode("ascii"),
                    mime_type="audio/wav",
                )
            ],
            "generation_config": {
                "transcription_config": {"language_codes": []}
            },
        }
    )

    assert request.model_dump(exclude_none=True)["input"] == [
        {
            "type": "audio",
            "data": base64.b64encode(b"wav bytes").decode("ascii"),
            "mime_type": "audio/wav",
        }
    ]


def test_playground_turn_transcribes_responds_and_synthesizes(monkeypatch):
    seen = {}

    def transcribe(audio, mime_type, language_codes):
        seen["audio"] = audio
        seen["mime_type"] = mime_type
        seen["language_codes"] = language_codes
        return "Hello there"

    def generate_reply(history, transcript):
        seen["history"] = history
        seen["transcript"] = transcript
        return "Hi!"

    monkeypatch.setattr(playground, "_transcribe_audio", transcribe)
    monkeypatch.setattr(playground, "_generate_reply", generate_reply)
    monkeypatch.setattr(
        playground,
        "_synthesize_speech",
        lambda text, voice, speed: {
            "audio_base64": "d2F2",
            "sample_rate": 24000,
            "duration_ms": 650,
        },
    )

    result = playground.run_playground_turn(
        audio_base64=base64.b64encode(b"wav data").decode("ascii"),
        mime_type="audio/wav",
        history=[
            {"role": "user", "content": "Earlier question"},
            {"role": "assistant", "content": "Earlier answer"},
        ],
        voice="af_sarah",
        speed=1,
        language_codes=["en-US"],
    )

    assert seen == {
        "audio": b"wav data",
        "mime_type": "audio/wav",
        "language_codes": ["en-US"],
        "history": [
            {"role": "user", "content": "Earlier question"},
            {"role": "assistant", "content": "Earlier answer"},
        ],
        "transcript": "Hello there",
    }
    assert result["transcript"] == "Hello there"
    assert result["reply"] == "Hi!"
    assert result["audio_base64"] == "d2F2"
    assert result["sample_rate"] == 24000
    assert set(result["timings"]) == {
        "transcription_ms",
        "response_ms",
        "tts_ms",
        "total_ms",
    }
    assert result["tts_error"] is None


def test_playground_turn_limits_sliding_history(monkeypatch):
    captured = {}
    monkeypatch.setattr(playground, "_transcribe_audio", lambda *_args: "Current turn")

    def generate_reply(history, _transcript):
        captured["history"] = history
        return "Reply"

    monkeypatch.setattr(playground, "_generate_reply", generate_reply)
    monkeypatch.setattr(
        playground,
        "_synthesize_speech",
        lambda *_args: {
            "audio_base64": "d2F2",
            "sample_rate": 24000,
            "duration_ms": 100,
        },
    )
    history = [
        {"role": "user", "content": f"Turn {index}"}
        for index in range(16)
    ]

    playground.run_playground_turn(
        base64.b64encode(b"audio").decode("ascii"),
        "audio/wav",
        history,
        "af_sarah",
        1,
    )

    assert len(captured["history"]) == 12
    assert captured["history"][0]["content"] == "Turn 4"
    assert captured["history"][-1]["content"] == "Turn 15"


def test_playground_turn_accepts_mp4_recording(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        playground,
        "_transcribe_audio",
        lambda audio, mime_type, _languages: seen.update(
            audio=audio, mime_type=mime_type
        ) or "Recorded speech",
    )
    monkeypatch.setattr(playground, "_generate_reply", lambda *_args: "Reply")
    monkeypatch.setattr(
        playground,
        "_synthesize_speech",
        lambda *_args: {
            "audio_base64": "d2F2",
            "sample_rate": 24000,
            "duration_ms": 100,
        },
    )

    playground.run_playground_turn(
        base64.b64encode(b"mp4 audio").decode("ascii"),
        "audio/mp4",
        [],
        "af_sarah",
        1,
    )

    assert seen == {"audio": b"mp4 audio", "mime_type": "audio/mp4"}


def test_playground_turn_reports_tts_failure(monkeypatch):
    monkeypatch.setattr(playground, "_transcribe_audio", lambda *_args: "Hello")
    monkeypatch.setattr(playground, "_generate_reply", lambda *_args: "Hi")

    def fail_synthesis(*_args):
        raise RuntimeError("Kokoro is not installed")

    monkeypatch.setattr(playground, "_synthesize_speech", fail_synthesis)

    result = playground.run_playground_turn(
        base64.b64encode(b"audio").decode("ascii"),
        "audio/wav",
        [],
        "af_sarah",
        1,
    )

    assert result["reply"] == "Hi"
    assert result["audio_base64"] is None
    assert "Kokoro is not installed" in result["tts_error"]


def test_playground_turn_reports_transcription_service_error(monkeypatch):
    monkeypatch.setattr(
        playground,
        "_transcribe_audio",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("permission denied")),
    )

    with pytest.raises(playground.PlaygroundServiceError, match="Gemini transcription failed"):
        playground.run_playground_turn(
            base64.b64encode(b"audio").decode("ascii"),
            "audio/wav",
            [],
            "af_sarah",
            1,
        )


def test_playground_route_returns_upstream_error_details(monkeypatch):
    def fail_turn(**_kwargs):
        raise playground.PlaygroundServiceError(
            "Gemini transcription", RuntimeError("model access denied")
        )

    monkeypatch.setattr(playground, "run_playground_turn", fail_turn)
    request = PlaygroundTurnRequest(
        audio_base64=base64.b64encode(b"audio").decode("ascii"),
        mime_type="audio/wav",
    )

    with pytest.raises(HTTPException) as error:
        handle_playground_turn(request)
    assert error.value.status_code == 502
    assert "model access denied" in error.value.detail


def test_playground_transcription_route_passes_audio_to_transcription_only(monkeypatch):
    calls = {}

    def transcribe(**kwargs):
        calls.update(kwargs)
        return {"transcript": "hello", "transcription_ms": 12}

    monkeypatch.setattr(playground, "transcribe_playground_audio", transcribe)
    request = PlaygroundTranscriptionRequest(
        audio_base64=base64.b64encode(b"audio").decode("ascii"),
        mime_type="audio/wav",
        language_codes=["en-US"],
    )

    assert handle_playground_transcription(request) == {
        "transcript": "hello",
        "transcription_ms": 12,
    }
    assert calls == {
        "audio_base64": request.audio_base64,
        "mime_type": "audio/wav",
        "language_codes": ["en-US"],
    }


@pytest.mark.parametrize(
    ("audio", "mime_type", "speed", "message"),
    [
        ("invalid!", "audio/wav", 1, "valid base64"),
        (base64.b64encode(b"audio").decode("ascii"), "audio/mp3", 1, "WAV, WebM, MP4, or OGG"),
        (base64.b64encode(b"audio").decode("ascii"), "audio/wav", 3, "between 0.5x and 2x"),
    ],
)
def test_playground_turn_rejects_invalid_input(audio, mime_type, speed, message):
    with pytest.raises(ValueError, match=message):
        playground.run_playground_turn(audio, mime_type, [], "af_sarah", speed)
