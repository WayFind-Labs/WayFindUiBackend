from fastapi import APIRouter, Request
from fastapi import HTTPException
from redis.exceptions import RedisError

from app.auth import create_session_token
from schemas.session import SessionResponse

router = APIRouter()


@router.post("/sessions", response_model=SessionResponse)
async def create_session(request: Request) -> SessionResponse:
    client_ip = request.client.host if getattr(request, "client", None) else "unknown"
    try:
        await request.app.state.rate_limiter.check_session_creation(client_ip)
        session_id = await request.app.state.session_store.create()
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="The session service is temporarily unavailable.") from exc
    token = create_session_token(session_id)
    return SessionResponse(session_id=session_id, token=token)
