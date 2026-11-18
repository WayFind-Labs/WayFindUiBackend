"""Bound enabled API write bodies before JSON or multipart parsing."""

from __future__ import annotations

from starlette.responses import JSONResponse


class _BodyTooLarge(Exception):
    pass


class IntakeBodyLimitMiddleware:
    def __init__(self, app, max_bytes: int = 16 * 1024, image_max_bytes: int = 11 * 1024 * 1024) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.image_max_bytes = image_max_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"} or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return

        limit = self.image_max_bytes if scope["path"].endswith("/images") else self.max_bytes

        headers = dict(scope.get("headers", []))
        try:
            declared_length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared_length = 0
        if declared_length > limit:
            await JSONResponse({"detail": "Request body is too large."}, status_code=413)(scope, receive, send)
            return

        received = 0

        async def bounded_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLarge()
            return message

        try:
            await self.app(scope, bounded_receive, send)
        except _BodyTooLarge:
            await JSONResponse({"detail": "Request body is too large."}, status_code=413)(scope, receive, send)
