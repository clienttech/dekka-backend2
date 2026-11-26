import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.engine import make_url
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles

from app.api.routes import admin_pitches, auth, dekka, uploads, websocket
from app.core.config import settings
from app.db.session import SessionLocal
from app.models import Pitch, User
from app.services.admin_account import ensure_admin_user
from app.scheduler.jobs import scheduler_loop

logger = logging.getLogger("dekka")


def migrate():
    root = Path(__file__).resolve().parent.parent
    database_url = make_url(settings.database_url)
    if database_url.get_backend_name() == "sqlite" and database_url.database not in (None, "", ":memory:"):
        Path(database_url.database).parent.mkdir(parents=True, exist_ok=True)
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    command.upgrade(cfg, "head")


def seed_admin(db: Session):
    ensure_admin_user(db)
    for slug, size, price in (("pitch_5", 5, 400), ("pitch_7", 7, 650)):
        if not db.query(Pitch).filter_by(slug=slug).first():
            db.add(Pitch(
                slug=slug, name=f"Pitch {size}-a-side", size=size,
                price_per_hour=price, opening_time="08:00",
                closing_time="23:00", timezone="Africa/Cairo", image_url=None,
            ))
    db.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.auto_migrate:
        migrate()
    Path(settings.media_dir).mkdir(parents=True, exist_ok=True)
    db = SessionLocal()
    seed_demo = False
    try:
        if settings.seed_demo and db.query(User).count() == 0:
            seed_demo = True
        else:
            seed_admin(db)
    finally:
        db.close()
    if seed_demo:
        from app.seed import seed

        seed()
    stop = asyncio.Event()
    task = asyncio.create_task(scheduler_loop(stop)) if settings.scheduler_enabled else None
    yield
    if task:
        stop.set()
        await task


app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(IntegrityError)
async def integrity_error_handler(_request: Request, _exc: IntegrityError):
    return JSONResponse(status_code=409, content={"code": "CONFLICT", "message_key": "resource_conflict", "details": {}})


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(_request: Request, exc: StarletteHTTPException):
    detail = exc.detail
    if isinstance(detail, dict):
        message_key = detail.get("message_key", "request_failed")
        details = detail.get("details", {})
    else:
        message_key = {
            401: "unauthorized", 403: "forbidden", 404: "not_found",
            409: "conflict", 422: "validation_error",
        }.get(exc.status_code, "request_failed")
        details = {"reason": detail}
    return JSONResponse(
        status_code=exc.status_code,
        headers=exc.headers,
        content={"code": f"HTTP_{exc.status_code}", "message_key": message_key, "details": details},
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request: Request, exc: RequestValidationError):
    if _request.url.path == "/api/v1/admin/pitches" or _request.url.path.startswith("/api/v1/admin/pitches/"):
        field_keys = {
            "name": "pitch_name_invalid",
            "slug": "pitch_slug_invalid",
            "size": "pitch_size_invalid",
            "price_per_hour": "pitch_price_invalid",
            "opening_time": "pitch_opening_time_invalid",
            "closing_time": "pitch_closing_time_invalid",
            "timezone": "pitch_timezone_invalid",
            "image_url": "pitch_image_url_invalid",
            "is_active": "pitch_is_active_invalid",
        }
        fields = {}
        for error in exc.errors():
            location = error.get("loc", ())
            field = location[-1] if location else None
            if isinstance(field, str) and field in field_keys:
                fields[field] = field_keys[field]
        message_key = next(iter(fields.values()), "pitch_request_invalid")
        return JSONResponse(
            status_code=422,
            content={
                "code": "VALIDATION_ERROR",
                "message_key": message_key,
                "details": {
                    "field_message_keys": fields,
                    "errors": jsonable_encoder(exc.errors()),
                },
            },
        )
    return JSONResponse(
        status_code=422,
        content={"code": "VALIDATION_ERROR", "message_key": "validation_error", "details": jsonable_encoder(exc.errors())},
    )


@app.get("/")
def root():
    return {"name": settings.app_name, "version": app.version, "docs": "/docs"}


@app.get("/health")
@app.get("/api/v1/health")
def health():
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ok", "database": "ok"}
    finally:
        db.close()


app.include_router(auth.router, prefix="/api/v1")
app.include_router(dekka.router, prefix="/api/v1")
app.include_router(admin_pitches.router, prefix="/api/v1")
app.include_router(uploads.router, prefix="/api/v1")
app.include_router(websocket.router, prefix="/api/v1")
app.mount("/media", StaticFiles(directory=settings.media_dir, check_dir=False), name="media")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.port)
