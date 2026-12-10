"""Task outcome metadata kept separate from the user-facing answer."""


class TaskAnswer(str):
    """A text response carrying the outcome reported by the runtime."""

    status: str
    error: str | None

    def __new__(cls, text: str, status: str = "completed", error: str | None = None):
        answer = super().__new__(cls, text)
        answer.status = status
        answer.error = error
        return answer
