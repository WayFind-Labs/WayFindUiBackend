import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.body_limit import IntakeBodyLimitMiddleware
from app.config import Settings
from app.main import create_app
from schemas.message import MessageRequest


@pytest.mark.asyncio
async def test_oversized_session_and_message_bodies_are_rejected_before_parsing():
    app = create_app(Settings(_env_file=None, redis_url="memory://demo"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        session = await client.post("/api/sessions", content=b"x" * 17_000)
        message = await client.post("/api/sessions/synthetic/messages", content=b"x" * 17_000)
        report = await client.post("/api/internal/children/found", content=b"x" * 17_000)
    assert session.status_code == 413
    assert message.status_code == 413
    assert report.status_code == 413


@pytest.mark.asyncio
async def test_chunked_body_limit_works_without_content_length():
    async def inner(scope, receive, send):
        while True:
            event = await receive()
            if not event.get("more_body", False):
                break

    middleware = IntakeBodyLimitMiddleware(inner, max_bytes=16)
    chunks = iter([
        {"type": "http.request", "body": b"1234567890", "more_body": True},
        {"type": "http.request", "body": b"abcdefghij", "more_body": False},
    ])
    sent = []

    async def receive():
        return next(chunks)

    async def send(message):
        sent.append(message)

    await middleware(
        {"type": "http", "method": "POST", "path": "/api/sessions", "headers": []},
        receive, send,
    )
    assert sent[0]["type"] == "http.response.start"
    assert sent[0]["status"] == 413


def test_structured_form_payload_is_bounded():
    with pytest.raises(ValidationError):
        MessageRequest(form_data={"found_location": "x" * 9_000})
