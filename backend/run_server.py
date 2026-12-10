"""Run the same-origin hosted app as one worker."""

import os

import uvicorn


if __name__ == "__main__":
    uvicorn.run(
        "backend.api.app:app",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        workers=1,
        limit_concurrency=16,
    )
