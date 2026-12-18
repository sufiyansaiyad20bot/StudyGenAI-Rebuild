import logging
import os
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db, embeddings, llm, vectorstore
from .config import settings
from .errors import AppError
from .routes import router

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s level=%(levelname)s logger=%(name)s msg=%(message)s",
)
log = logging.getLogger("studygen")

app = FastAPI(title="Study Gen AI", version="1.0.0")


@app.on_event("startup")
def startup():
    db.init_db()
    embeddings.embedder.start_background_load()  # load the local model once, in the background
    log.info("startup llm_configured=%s embed_model=%s vectors=%s", llm.is_configured(), settings.EMBED_MODEL, vectorstore.backend_name())


@app.middleware("http")
async def request_log(request: Request, call_next):
    rid = uuid.uuid4().hex[:8]
    t0 = time.time()
    try:
        response = await call_next(request)
    except Exception:
        log.exception("unhandled error id=%s path=%s", rid, request.url.path)
        response = JSONResponse(status_code=500, content={"detail": "Something went wrong on the server. Please try again.", "code": "server_error"})
    log.info("request id=%s method=%s path=%s status=%s ms=%d", rid, request.method, request.url.path,
             response.status_code, (time.time() - t0) * 1000)
    response.headers["X-Request-ID"] = rid
    return response


# CORS is added last so it is the outermost layer: even error responses carry CORS headers.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    return JSONResponse(status_code=exc.status, content={"detail": exc.message, "code": exc.code})


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    field = ".".join(str(p) for p in first.get("loc", []) if p not in ("body", "query"))
    return JSONResponse(status_code=422, content={"detail": f"Invalid input{' for ' + field if field else ''}: {first.get('msg', 'check your data')}.", "code": "validation"})


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("unhandled error path=%s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Something went wrong on the server. Please try again.", "code": "server_error"})


app.include_router(router)


# Serve the built frontend from the same origin for single-URL deploys (Docker).
# Mounted only when the built assets are present; local dev uses the Vite server on :5173.
STATIC_DIR = Path(os.getenv("STATIC_DIR") or (Path(__file__).resolve().parent.parent / "static"))
if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
