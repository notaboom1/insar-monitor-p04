"""Lightweight error types shared by API routes and optional processors."""


class PSRunError(ValueError):
    """An expected persisted PS job or capability failure."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")
