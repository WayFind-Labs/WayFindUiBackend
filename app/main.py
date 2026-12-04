from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings
from app.body_limit import IntakeBodyLimitMiddleware
from app.rate_limit import RateLimiter
from app.routes.cases import router as cases_router
from app.routes.children import router as children_router
from app.routes.children import found_router
from app.routes.admin_reports import router as admin_reports_router
from app.routes.admin_reports import intake_router as admin_intake_router
from app.routes.admin_reports import matches_router as admin_matches_router
from app.routes.admin_reports import history_router as admin_history_router
from app.routes.events import router as events_router
from app.routes.face_embeddings import router as face_embeddings_router
from app.routes.matching_candidates import router as matching_candidates_router
from app.routes.guardians import router as guardians_router
from app.routes.images import router as images_router
from app.routes.messages import router as messages_router
from app.routes.private_media import router as private_media_router
from app.routes.report_intakes import router as report_intakes_router
from app.routes.sessions import router as sessions_router
from app.session import SessionStore
from services.agent_client import AgentClient
from services.child_repository import ChildRepository
from services.event_broker import EventBroker
from services.face_embedding_repository import FaceEmbeddingRepository
from services.matching_candidate_repository import MatchingCandidateRepository
from services.guardian_repository import GuardianRepository
from services.image_service import ImageService
from services.private_media_repository import PrivateMediaRepository
from services.report_intake_repository import ReportIntakeRepository


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    app.state.session_store = SessionStore(settings.redis_url)
    app.state.rate_limiter = RateLimiter(
        redis_url=settings.redis_url,
        message_limit=settings.rate_limit_messages_per_minute,
        image_limit=settings.rate_limit_images_per_hour,
        session_limit=settings.rate_limit_sessions_per_minute,
        message_ip_limit=settings.rate_limit_messages_per_ip_per_minute,
    )
    app.state.agent_client = AgentClient(
        base_url=settings.agent_service_url,
        api_key=settings.shelter_backend_api_key,
    )
    app.state.event_broker = EventBroker()
    app.state.image_service = ImageService(settings)
    app.state.child_repository = ChildRepository(settings.database_url)
    app.state.guardian_repository = GuardianRepository()
    app.state.report_intake_repository = ReportIntakeRepository(settings.database_url)
    app.state.private_media_repository = PrivateMediaRepository(settings.database_url)
    app.state.face_embedding_repository = FaceEmbeddingRepository(settings)
    app.state.matching_candidate_repository = MatchingCandidateRepository(settings.database_url)
    try:
        yield
    finally:
        await app.state.event_broker.close()
        await app.state.agent_client.close()
        await app.state.rate_limiter.close()
        await app.state.session_store.close()
        await app.state.child_repository.close()
        await app.state.report_intake_repository.close()
        await app.state.private_media_repository.close()
        await app.state.face_embedding_repository.close()
        await app.state.matching_candidate_repository.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="WayFind UI Backend", lifespan=lifespan)
    app.state.settings = settings
    app.state.child_repository = ChildRepository(settings.database_url)
    app.state.guardian_repository = GuardianRepository()
    app.state.report_intake_repository = ReportIntakeRepository(settings.database_url)
    app.state.private_media_repository = PrivateMediaRepository(settings.database_url)
    app.state.face_embedding_repository = FaceEmbeddingRepository(settings)
    app.state.matching_candidate_repository = MatchingCandidateRepository(settings.database_url)
    app.state.session_store = SessionStore(settings.redis_url)
    app.state.rate_limiter = RateLimiter(
        redis_url=settings.redis_url,
        message_limit=settings.rate_limit_messages_per_minute,
        image_limit=settings.rate_limit_images_per_hour,
        session_limit=settings.rate_limit_sessions_per_minute,
        message_ip_limit=settings.rate_limit_messages_per_ip_per_minute,
    )
    app.state.agent_client = AgentClient(
        base_url=settings.agent_service_url,
        api_key=settings.shelter_backend_api_key,
    )
    app.state.event_broker = EventBroker()
    app.state.image_service = ImageService(settings)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(
        IntakeBodyLimitMiddleware,
        image_max_bytes=(settings.max_image_size_mb + 1) * 1024 * 1024,
    )

    api_router = APIRouter(prefix="/api")
    api_router.include_router(sessions_router)
    api_router.include_router(messages_router)
    api_router.include_router(found_router)
    api_router.include_router(report_intakes_router)
    if settings.enable_private_media_uploads:
        api_router.include_router(private_media_router)
    if settings.enable_biometric_embeddings:
        api_router.include_router(face_embeddings_router)
    if settings.enable_candidate_retrieval:
        api_router.include_router(matching_candidates_router)
    api_router.include_router(admin_reports_router)
    api_router.include_router(admin_intake_router)
    api_router.include_router(admin_history_router)
    if settings.enable_candidate_retrieval:
        api_router.include_router(admin_matches_router)
    api_router.include_router(events_router)
    # Candidate search, guardian registration and media upload are deferred
    # until durable storage, privacy and authorization controls are deployed.
    if settings.enable_deferred_features:
        api_router.include_router(images_router)
        api_router.include_router(children_router)
        api_router.include_router(guardians_router)
    if settings.enable_deferred_features:
        api_router.include_router(cases_router)
    app.include_router(api_router)

    @app.get("/health", tags=["Health"])
    async def health_check() -> dict:
        return {"status": "ok", "service": "wayfind-ui-backend"}

    @app.get("/ready", tags=["Health"])
    async def readiness_check() -> JSONResponse:
        """Check the required credentials, database and agent service."""
        missing: list[str] = []
        if settings.secret_key == "changeme-jwt-secret":
            missing.append("SECRET_KEY")
        if settings.shelter_backend_api_key == "changeme-dev-secret":
            missing.append("SHELTER_BACKEND_API_KEY")
        if not settings.agent_service_url:
            missing.append("AGENT_SERVICE_URL")
        if not settings.database_url:
            missing.append("DATABASE_URL")
        if not settings.redis_url or settings.redis_url.startswith("memory"):
            missing.append("REDIS_URL")
        if settings.enable_private_media_uploads:
            for key, value in (
                ("MEDIA_ENCRYPTION_KEY", settings.media_encryption_key),
                ("MEDIA_ENCRYPTION_KEY_ID", settings.media_encryption_key_id),
                ("MEDIA_S3_ENDPOINT", settings.media_s3_endpoint),
                ("MEDIA_S3_BUCKET", settings.media_s3_bucket),
                ("MEDIA_S3_ACCESS_KEY", settings.media_s3_access_key),
                ("MEDIA_S3_SECRET_KEY", settings.media_s3_secret_key),
            ):
                if not value:
                    missing.append(key)
        if settings.enable_biometric_embeddings:
            for key, value in (
                ("BIOMETRIC_WORKER_KEY", settings.biometric_worker_key),
                ("MEDIA_ENCRYPTION_KEY", settings.media_encryption_key),
                ("MEDIA_ENCRYPTION_KEY_ID", settings.media_encryption_key_id),
            ):
                if not value and key not in missing:
                    missing.append(key)
        if missing:
            return JSONResponse(status_code=503, content={"status": "not_ready", "missing": missing})
        try:
            import asyncpg
            import httpx
            from redis.asyncio import Redis

            connection = await asyncpg.connect(settings.database_url, timeout=3)
            try:
                migrated_tables = await connection.fetchval(
                    """SELECT (to_regclass('public.found_child_reports') IS NOT NULL)::int
                            + (to_regclass('public.missing_child_reports') IS NOT NULL)::int
                            + (to_regclass('public.advance_child_registrations') IS NOT NULL)::int""",
                    timeout=3,
                )
                if migrated_tables != 3:
                    raise RuntimeError("Wayfind report intake migration is missing")
                if settings.enable_private_media_uploads and not await connection.fetchval(
                    "SELECT to_regclass('public.private_media_assets') IS NOT NULL", timeout=3,
                ):
                    raise RuntimeError("Private media metadata migration is missing")
                if (settings.enable_private_media_uploads or settings.enable_biometric_embeddings) and not await connection.fetchval(
                    "SELECT to_regclass('public.private_face_embeddings') IS NOT NULL", timeout=3,
                ):
                    raise RuntimeError("Face embedding migration is missing")
                if (settings.enable_private_media_uploads or settings.enable_biometric_embeddings) and not await connection.fetchval(
                    "SELECT to_regclass('public.private_face_embedding_jobs') IS NOT NULL", timeout=3,
                ):
                    raise RuntimeError("Face embedding jobs migration is missing")
                if settings.enable_private_media_uploads or settings.enable_biometric_embeddings:
                    from services.private_media import decode_key

                    available_keys = {
                        **settings.media_decryption_keys,
                        settings.media_encryption_key_id: settings.media_encryption_key,
                    }
                    decode_key(settings.media_encryption_key)
                    active_key_rows = await connection.fetch(
                        "SELECT DISTINCT key_id FROM private_media_assets WHERE deleted_at IS NULL",
                        timeout=3,
                    )
                    for row in active_key_rows:
                        key = available_keys.get(row["key_id"])
                        if not key:
                            raise RuntimeError("An active image encryption key is unavailable")
                        decode_key(key)
                if settings.enable_candidate_retrieval and not await connection.fetchval(
                    "SELECT to_regclass('public.private_match_evaluations') IS NOT NULL", timeout=3,
                ):
                    raise RuntimeError("Private match evidence migration is missing")
                if not await connection.fetchval(
                    "SELECT to_regclass('public.case_status_events') IS NOT NULL", timeout=3,
                ):
                    raise RuntimeError("Case status history migration is missing")
            finally:
                await connection.close()
            async with httpx.AsyncClient(timeout=3) as client:
                response = await client.get(
                    f"{settings.agent_service_url.rstrip('/')}/ready",
                    headers={"X-Internal-Key": settings.shelter_backend_api_key},
                )
                response.raise_for_status()
            redis = Redis.from_url(settings.redis_url, socket_connect_timeout=3, socket_timeout=3)
            try:
                await redis.ping()
            finally:
                await redis.aclose()
        except Exception:
            return JSONResponse(status_code=503, content={"status": "not_ready", "dependency": "database_agent_or_redis"})
        return JSONResponse(status_code=200, content={"status": "ready"})

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, _exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": "The request could not be validated."},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        _request: Request, _exc: Exception
    ) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={"detail": "An internal server error occurred."},
        )

    return app


app = create_app()
