"""FastAPI entry point. Firebase Hosting forwards /api/** here."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .config import settings
from .routes import clans, feed, me, notifications, safety, today

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

MAX_BODY_BYTES = 7 * 1024 * 1024


def create_app() -> FastAPI:
    s = settings()
    api = FastAPI(
        title="CRUSH API",
        version="0.1.0",
        docs_url="/api/docs" if s.api_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if s.api_docs else None,
    )

    @api.middleware("http")
    async def guard(request: Request, call_next):
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_BODY_BYTES:
            response = JSONResponse({"detail": "That upload is too large."}, status_code=413)
        else:
            response = await call_next(request)
        # Responses are personal. Keep them out of the Hosting CDN and browser caches.
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @api.get("/api/health", tags=["health"])
    def health() -> dict:
        return {"ok": True}

    for module in (me, today, clans, feed, safety, notifications):
        api.include_router(module.router)
    return api


app = create_app()
