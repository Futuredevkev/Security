"""Optional, independently operated commercial platform."""


class Refusal(Exception):
    """Expected application refusal with a safe machine-readable code."""

    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code
