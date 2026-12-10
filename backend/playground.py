"""Single-agent voice playground: Gemini transcription, Brain reply, Kokoro speech."""

import base64
import importlib.util
import io
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

logger = logging.getLogger(__name__)

DEFAULT_KOKORO_SCRIPT = Path(
    r"E:\Personal\Code\Project\Tech\TTS\kokoro\Multi_Voices\Multi_Voice.py"
)
_kokoro_lock = threading.Lock()
_kokoro_generator = None
_kokoro_script_path: Optional[Path] = None


class PlaygroundInputError(ValueError):
    """Request data that should be corrected by the Playground client."""


class PlaygroundServiceError(RuntimeError):
    """A failure from one of the remote or configured Playground services."""

    def __init__(self, stage: str, cause: Exception):
        message = str(cause)
        for key_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            secret = os.getenv(key_name)
            if secret:
                message = message.replace(secret, "[redacted]")
        super().__init__(f"{stage} failed: {type(cause).__name__}: {message}")


def _transcribe_audio(audio: bytes, mime_type: str, language_codes: List[str]) -> str:
    from google import genai
    from google.genai._gaos.types.interactions.audiocontent import AudioContent
    from google.genai._gaos.types.interactions.textcontent import TextContent

    client = genai.Client()
    try:
        audio_input = AudioContent(
            data=base64.b64encode(audio).decode("ascii"),
            mime_type=mime_type,
        )
        interaction = client.interactions.create(
            model=os.getenv("PLAYGROUND_TRANSCRIPTION_MODEL", "gemini-3.5-transcribe"),
            input=[audio_input],
            generation_config={
                "transcription_config": {
                    "language_codes": language_codes,
                }
            },
        )
        transcript = (getattr(interaction, "output_text", None) or "").strip()
        if not transcript:
            logger.warning(
                "Gemini Transcribe returned no text; retrying with audio understanding."
            )
            interaction = client.interactions.create(
                model=os.getenv(
                    "PLAYGROUND_TRANSCRIPTION_FALLBACK_MODEL",
                    "gemini-3.8-flash",
                ),
                input=[
                    audio_input,
                    TextContent(
                        text=(
                            "Transcribe only the words actually spoken in this audio. "
                            "Return only the transcript, in the language spoken. "
                            "Do not answer the speaker or describe the audio. "
                            "If no intelligible speech is present, return an empty response."
                        )
                    ),
                ],
            )
            transcript = (getattr(interaction, "output_text", None) or "").strip()
        if not transcript:
            raise RuntimeError(
                "Gemini returned no transcript from either transcription model. "
                "Check that the recording contains audible speech and try again."
            )
        return transcript
    finally:
        client.close()


def _decode_audio(audio_base64: str, mime_type: str) -> bytes:
    try:
        audio = base64.b64decode(audio_base64, validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise PlaygroundInputError("Audio must be valid base64 data.") from exc
    if not audio:
        raise PlaygroundInputError("Audio recording is empty.")
    if len(audio) > 10 * 1024 * 1024:
        raise PlaygroundInputError("Audio clips must be 10 MB or smaller.")
    if mime_type not in {"audio/wav", "audio/webm", "audio/mp4", "audio/ogg"}:
        raise PlaygroundInputError("Audio format must be WAV, WebM, MP4, or OGG.")
    return audio


def transcribe_playground_audio(
    audio_base64: str,
    mime_type: str,
    language_codes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Transcribe a Playground recording without generating an Arya reply."""
    audio = _decode_audio(audio_base64, mime_type)
    started = time.perf_counter()
    try:
        transcript = _transcribe_audio(audio, mime_type, language_codes or [])
    except Exception as exc:
        logger.exception("Playground Gemini transcription failed.")
        raise PlaygroundServiceError("Gemini transcription", exc) from exc
    return {
        "transcript": transcript,
        "transcription_ms": round((time.perf_counter() - started) * 1000),
    }


def _generate_reply(history: List[Dict[str, str]], transcript: str) -> str:
    from backend.agent.brain_langchain.langchain_wrapper import BrainChatModel

    messages = [
        SystemMessage(
            content=(
                "You are a friendly, concise voice conversation partner. "
                "Reply naturally and briefly, as in a live conversation. "
                "You have no tools and must not claim to perform external actions."
            )
        )
    ]
    for item in history[-12:]:
        content = item["content"][:4000]
        messages.append(
            HumanMessage(content=content)
            if item["role"] == "user"
            else AIMessage(content=content)
        )
    messages.append(HumanMessage(content=transcript))

    result = BrainChatModel(temperature=0.6, max_tokens=256).invoke(messages)
    content = result.content
    if isinstance(content, str):
        reply = content.strip()
    elif isinstance(content, list):
        reply = "\n".join(
            str(part["text"])
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ).strip()
    else:
        reply = str(content or "").strip()
    if not reply:
        raise RuntimeError("The conversation model returned an empty reply.")
    return reply


def _get_kokoro_generator():
    global _kokoro_generator, _kokoro_script_path

    script_path = Path(
        os.getenv("KOKORO_SCRIPT_PATH", str(DEFAULT_KOKORO_SCRIPT))
    ).expanduser()
    if not script_path.is_file():
        raise FileNotFoundError(
            f"Kokoro voice script not found at {script_path}. "
            "Set KOKORO_SCRIPT_PATH to Multi_Voice.py."
        )

    with _kokoro_lock:
        if _kokoro_generator is None or _kokoro_script_path != script_path:
            spec = importlib.util.spec_from_file_location("playground_kokoro_voice_script", script_path)
            if spec is None or spec.loader is None:
                raise ImportError(f"Could not load Kokoro script at {script_path}.")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            generator_type = getattr(module, "KokoroBatchGenerator", None)
            if generator_type is None:
                raise AttributeError(
                    f"{script_path} does not define KokoroBatchGenerator."
                )
            _kokoro_generator = generator_type(lang_code="a")
            _kokoro_script_path = script_path
        return _kokoro_generator


def _synthesize_speech(text: str, voice: str, speed: float) -> Dict[str, Any]:
    import soundfile

    generator = _get_kokoro_generator()
    if voice not in generator.voices:
        raise ValueError(f"Unknown Kokoro voice: {voice}")
    audio = generator.generate_audio(text, voice=voice, speed=speed)
    if audio is None or len(audio) == 0:
        raise RuntimeError("Kokoro did not generate any speech audio.")

    output = io.BytesIO()
    soundfile.write(output, audio, generator.sample_rate, format="WAV", subtype="PCM_16")
    return {
        "audio_base64": base64.b64encode(output.getvalue()).decode("ascii"),
        "sample_rate": generator.sample_rate,
        "duration_ms": round(len(audio) / generator.sample_rate * 1000),
    }


def run_playground_turn(
    audio_base64: str,
    mime_type: str,
    history: List[Dict[str, str]],
    voice: str,
    speed: float,
    language_codes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Transcribe one VAD-delimited audio turn, answer without tools, and synthesize Kokoro audio."""
    audio = _decode_audio(audio_base64, mime_type)
    if not 0.5 <= speed <= 2:
        raise PlaygroundInputError("Speech speed must be between 0.5x and 2x.")

    bounded_history = [
        {"role": item["role"], "content": item["content"][:4000]}
        for item in history[-12:]
        if item.get("role") in {"user", "assistant"}
        and isinstance(item.get("content"), str)
    ]

    started = time.perf_counter()
    stage_started = started
    try:
        transcript = _transcribe_audio(audio, mime_type, language_codes or [])
    except Exception as exc:
        logger.exception("Playground Gemini transcription failed.")
        raise PlaygroundServiceError("Gemini transcription", exc) from exc
    timings = {"transcription_ms": round((time.perf_counter() - stage_started) * 1000)}

    stage_started = time.perf_counter()
    try:
        reply = _generate_reply(bounded_history, transcript)
    except Exception as exc:
        logger.exception("Playground Arya response failed.")
        raise PlaygroundServiceError("Arya response", exc) from exc
    timings["response_ms"] = round((time.perf_counter() - stage_started) * 1000)

    stage_started = time.perf_counter()
    result: Dict[str, Any] = {
        "transcript": transcript,
        "reply": reply,
        "audio_base64": None,
        "sample_rate": None,
        "speech_duration_ms": None,
        "timings": timings,
        "tts_error": None,
    }
    try:
        speech = _synthesize_speech(reply, voice, speed)
        result.update(
            audio_base64=speech["audio_base64"],
            sample_rate=speech["sample_rate"],
            speech_duration_ms=speech["duration_ms"],
        )
    except Exception as exc:
        logger.exception("Playground Kokoro speech synthesis failed.")
        result["tts_error"] = (
            f"Kokoro TTS failed: {exc}. Install Kokoro and soundfile in the backend "
            "Python environment or set KOKORO_SCRIPT_PATH."
        )
    timings["tts_ms"] = round((time.perf_counter() - stage_started) * 1000)
    timings["total_ms"] = round((time.perf_counter() - started) * 1000)
    return result
