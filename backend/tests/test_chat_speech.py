import base64
import io
import wave
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend import chat_speech
from backend.agent.brain_langchain import langchain_wrapper
from backend.api.routes.chat import ChatSpeechRequest, handle_chat_speech, handle_chat_voices


def test_spoken_script_uses_separate_prompt_and_excludes_quoted_code(monkeypatch):
    class Narrator:
        def __init__(self, **kwargs):
            pass

        def invoke(self, messages):
            assert messages[0].content == chat_speech.SPEECH_SYSTEM_PROMPT
            assert messages[1].content == "Here is your example. The code is available in the chat. See the docs."
            return SimpleNamespace(content="**Your example** is ready. The code is in chat.")

    monkeypatch.setattr(langchain_wrapper, "BrainChatModel", Narrator)
    reply = "## Here is your example.\n\n> ```py\n> print('not spoken')\n> ```\n\nSee [the docs](https://example.com)."
    assert chat_speech.prepare_spoken_reply(reply) == "Your example is ready. The code is in chat."
    assert "print(" in reply


def test_plain_spoken_script_keeps_reply_if_narration_fails(monkeypatch):
    def unavailable(**kwargs):
        raise RuntimeError("narrator unavailable")

    monkeypatch.setattr(langchain_wrapper, "BrainChatModel", unavailable)
    assert chat_speech.prepare_spoken_reply("**Completed.**\n\n```\nsecret_code()\n```") == (
        "Completed. The code is available in the chat."
    )


def test_piper_route_selects_voice_and_returns_wav(monkeypatch, tmp_path):
    for filename in ("test.onnx", "test.onnx.json"):
        (tmp_path / filename).touch()
    monkeypatch.setenv("PIPER_VOICES_DIR", str(tmp_path))
    monkeypatch.setattr(chat_speech, "prepare_spoken_reply", lambda _: "Spoken words.")

    class Piper:
        def synthesize_wav(self, text, wav_file):
            assert text == "Spoken words."
            wav_file.setparams((1, 2, 16_000, 0, "NONE", "not compressed"))
            wav_file.writeframes(b"\x00\x00" * 160)

    def voice(path):
        assert path == tmp_path / "test.onnx"
        return Piper()

    monkeypatch.setattr(chat_speech, "_piper_voice", voice)
    assert handle_chat_voices("piper") == {"voices": ["test"], "languages": []}
    result = handle_chat_speech(ChatSpeechRequest(reply="Reply", voice="test"))
    assert result["spoken_text"] == "Spoken words."
    with wave.open(io.BytesIO(base64.b64decode(result["audio_base64"]))) as wav_file:
        assert wav_file.getnframes() == 160
    with pytest.raises(HTTPException) as failure:
        handle_chat_speech(ChatSpeechRequest(reply="Reply", voice="../invalid"))
    assert failure.value.status_code == 400


def test_coqui_route_uses_the_selected_speaker_and_language(monkeypatch):
    choices = []
    model = SimpleNamespace(
        speakers=["first", "second"],
        languages=["en", "hi"],
        synthesizer=SimpleNamespace(output_sample_rate=22_050),
    )

    def tts(**options):
        choices.append(options)
        return [0.0, 0.1, 0.0]

    model.tts = tts
    monkeypatch.setattr(chat_speech, "_coqui_model", lambda: model)
    monkeypatch.setattr(chat_speech, "prepare_spoken_reply", lambda _: "Spoken words.")
    assert handle_chat_voices("coqui") == {"voices": ["first", "second"], "languages": ["en", "hi"]}
    handle_chat_speech(ChatSpeechRequest(reply="Reply", engine="coqui", voice="second", language="hi"))
    assert choices == [{"text": "Spoken words.", "speaker": "second", "language": "hi"}]
