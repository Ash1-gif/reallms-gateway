"""Shared ASGI test helper: request-body read for fake ASGI apps."""

from __future__ import annotations


async def read_asgi_body(receive) -> bytes | None:
    """Accumulate the ASGI request body from ``receive`` messages.

    Returns ``None`` when the client disconnects mid-read
    (``http.disconnect``); the caller should then abandon the request
    without sending a response.
    """
    body = b""
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        body += message.get("body", b"")
        if not message.get("more_body", False):
            return body
