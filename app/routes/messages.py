from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import RedisError

from app.auth import verify_session_token
from schemas.message import AgentEvent, MessageRequest
from services.agent_client import AgentClient, AgentClientError

router = APIRouter()
bearer_scheme = HTTPBearer()


def get_current_session(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> str:
    return verify_session_token(credentials.credentials)


def get_agent_client(request: Request) -> AgentClient:
    return request.app.state.agent_client


@router.get("/sessions/{session_id}/snapshot", response_model=list[AgentEvent])
async def get_snapshot(
    session_id: str,
    request: Request,
    current_session: str = Depends(get_current_session),
    agent_client: AgentClient = Depends(get_agent_client),
) -> list[AgentEvent]:
    if session_id != current_session:
        raise HTTPException(status_code=403, detail="Session does not match the access token.")
    try:
        if not await request.app.state.session_store.exists(session_id):
            raise HTTPException(status_code=410, detail="This conversation has expired. Start a new conversation.")
        events = await agent_client.get_snapshot(session_id)
        if not await request.app.state.session_store.touch(session_id):
            raise HTTPException(status_code=410, detail="This conversation has expired. Start a new conversation.")
        return events
    except AgentClientError as exc:
        raise HTTPException(status_code=502, detail="The agent service is temporarily unavailable.") from exc
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="The session service is temporarily unavailable.") from exc


@router.post("/sessions/{session_id}/messages", response_model=list[AgentEvent])
async def send_message(
    session_id: str,
    body: MessageRequest,
    request: Request,
    current_session: str = Depends(get_current_session),
    agent_client: AgentClient = Depends(get_agent_client),
) -> list[AgentEvent]:
    if session_id != current_session:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Session does not match the access token.",
        )

    try:
        client_ip = request.client.host if getattr(request, "client", None) else "unknown"
        await request.app.state.rate_limiter.check_message_ip(client_ip)
        await request.app.state.rate_limiter.check_message(session_id)
        if body.form_data is not None:
            event_payload = {
                "type": "user_form_response",
                "form_data": body.form_data,
            }
        elif body.media_id and not body.content:
            event_payload = {
                "type": "user_image",
                "media_id": body.media_id,
            }
        else:
            event_payload = {
                "type": "user_message",
                "content": body.content or "",
                "media_id": body.media_id,
            }

        async with request.app.state.session_store.turn_lock(session_id) as acquired:
            if not acquired:
                raise HTTPException(status_code=409, detail="Another message is being processed for this session.")
            if not await request.app.state.session_store.exists(session_id):
                raise HTTPException(status_code=410, detail="This conversation has expired. Start a new conversation.")
            events = await agent_client.send_event(session_id, event_payload)
    except AgentClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The agent service is temporarily unavailable.",
        ) from exc
    except RedisError as exc:
        raise HTTPException(
            status_code=503, detail="The session service is temporarily unavailable."
        ) from exc

    for event in events:
        await request.app.state.event_broker.push(session_id, event)
    try:
        if not await request.app.state.session_store.touch(session_id):
            raise HTTPException(status_code=410, detail="This conversation has expired. Start a new conversation.")
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="The session service is temporarily unavailable.") from exc
    return events
