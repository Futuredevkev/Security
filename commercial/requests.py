"""Request helpers shared by the staff application and the customer portal."""

from fastapi import Request
from fastapi.responses import JSONResponse

from .service import Refusal


def error_response(status: int, code: str) -> JSONResponse:
    """Return an error code that no cache may keep."""
    return JSONResponse(
        {"detail": code}, status_code=status, headers={"Cache-Control": "no-store"}
    )


async def read_bounded_body(request: Request, max_bytes: int) -> bytes:
    """Read a binary upload stream without exceeding max_bytes in memory."""
    chunks = bytearray()
    async for chunk in request.stream():
        if len(chunks) + len(chunk) > max_bytes:
            raise Refusal(413, "invalid_input")
        chunks.extend(chunk)
    return bytes(chunks)
