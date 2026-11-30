"""FastAPI entrypoint for the Python backend."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api_analytics import router as analytics_router
from .api_auth import me_router, router as auth_router
from .api_config import router as config_router
from .api_runs import router as runs_router
from .db import init_db
from .settings import settings


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="DataFoundry Python API",
    version="0.1.0",
    description="Python rewrite of the DataFoundry backend: auth, workspace config, read-only SQL, audit.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["Content-Type", "Authorization", "Idempotency-Key", "If-Match", "X-CSRF-Token"],
)


@app.exception_handler(HTTPException)
async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
    detail: Any = exc.detail
    if isinstance(detail, dict) and "code" in detail:
        body = {"success": False, "error": detail}
    else:
        body = {"success": False, "error": {"code": "HTTP_ERROR", "message": str(detail)}}
    return JSONResponse(status_code=exc.status_code, content=body)


@app.exception_handler(Exception)
async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=500,
        content={"success": False, "error": {"code": "INTERNAL_ERROR", "message": str(exc)}},
    )


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "datafoundry-python-api",
        "version": "0.1.0",
        "metadataDb": str(settings.metadata_db),
        "port": settings.port,
    }


app.include_router(auth_router)
app.include_router(me_router)
app.include_router(config_router)
app.include_router(runs_router)
app.include_router(analytics_router)


def main() -> None:
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    main()
