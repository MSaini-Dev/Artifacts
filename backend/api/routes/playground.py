"""Playground API endpoints."""

from fastapi import APIRouter

from ..shared import (
    HTTPException,
)

from ..schemas import (
    PlaygroundTranscriptionRequest,
    PlaygroundTurnRequest,
)


router = APIRouter()

@router.post("/api/playground/turn")
def handle_playground_turn(req: PlaygroundTurnRequest):
    from backend.playground import (
        PlaygroundInputError,
        PlaygroundServiceError,
        run_playground_turn,
    )

    try:
        return run_playground_turn(
            audio_base64=req.audio_base64,
            mime_type=req.mime_type,
            history=[message.model_dump() for message in req.history],
            voice=req.voice,
            speed=req.speed,
            language_codes=req.language_codes,
        )
    except PlaygroundInputError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except PlaygroundServiceError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@router.post("/api/playground/transcribe")
def handle_playground_transcription(req: PlaygroundTranscriptionRequest):
    from backend.playground import (
        PlaygroundInputError,
        PlaygroundServiceError,
        transcribe_playground_audio,
    )

    try:
        return transcribe_playground_audio(
            audio_base64=req.audio_base64,
            mime_type=req.mime_type,
            language_codes=req.language_codes,
        )
    except PlaygroundInputError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except PlaygroundServiceError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

__all__ = [
    "handle_playground_turn",
    "handle_playground_transcription",
]
