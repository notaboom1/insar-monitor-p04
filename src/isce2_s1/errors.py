"""Stable error codes for applications embedding the Sentinel-1 processor."""


class ProcessingError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


class CancelledError(ProcessingError):
    def __init__(self):
        super().__init__("CANCELLED", "Processing was cancelled by the host application")
