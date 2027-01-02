"""
HEIC2ANY — FastAPI Web SaaS Entrypoint.

Run locally with:
    python -m uvicorn web:app --reload
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response

from app.config import Settings, load_settings
from app.errors import register_exception_handlers
from app.routes import api, pages
from app.security import SlidingWindowRateLimiter
from app.services.conversion_service import ConversionService
from app.storage import EphemeralJobStore
from converter import ensure_heif_support

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

STATIC_DIR = Path(__file__).resolve().parent / "app" / "static"


def _build_csp(adsense_live: bool) -> str:
    script_src = "'self'"
    frame_src = "'self'"
    connect_src = "'self'"
    img_src = "'self' data: blob:"
    style_src = "'self' 'unsafe-inline' https://fonts.googleapis.com"
    font_src = "'self' https://fonts.gstatic.com data:"

    if adsense_live:
        script_src += (
            " 'unsafe-inline' https://pagead2.googlesyndication.com"
            " https://*.googlesyndication.com"
            " https://adservice.google.com https://tpc.googlesyndication.com"
            " https://fundingchoicesmessages.google.com"
            " https://*.adtrafficquality.google"
        )
        frame_src += (
            " https://googleads.g.doubleclick.net https://tpc.googlesyndication.com"
            " https://www.google.com https://fundingchoicesmessages.google.com"
            " https://*.adtrafficquality.google"
        )
        connect_src += (
            " https://pagead2.googlesyndication.com https://*.googlesyndication.com"
            " https://googleads.g.doubleclick.net"
            " https://fundingchoicesmessages.google.com"
            " https://*.adtrafficquality.google"
        )
        img_src += (
            " https://pagead2.googlesyndication.com https://*.googlesyndication.com"
            " https://googleads.g.doubleclick.net"
            " https://www.google.com https://*.googleusercontent.com"
            " https://*.adtrafficquality.google"
        )

    return (
        f"default-src 'self'; "
        f"script-src {script_src}; "
        f"style-src {style_src}; "
        f"font-src {font_src}; "
        f"img-src {img_src}; "
        f"frame-src {frame_src}; "
        f"connect-src {connect_src}; "
        f"object-src 'none'; "
        f"base-uri 'self'; "
        f"form-action 'self'"
    )


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    app_settings = custom_settings if custom_settings is not None else load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        ensure_heif_support()
        app.state.job_store.start()
        try:
            yield
        finally:
            app.state.conversion_service.shutdown()
            app.state.job_store.stop()

    app = FastAPI(
        title=f"{app_settings.app_name} API",
        description=app_settings.tagline,
        version="2.0.0",
        docs_url="/api/docs" if app_settings.debug else None,
        redoc_url=None,
        lifespan=lifespan,
    )

    store = EphemeralJobStore(
        base_dir=app_settings.temp_storage_dir,
        retention_seconds=app_settings.file_retention_seconds,
        cleanup_interval_seconds=app_settings.cleanup_interval_seconds,
    )
    service = ConversionService(settings=app_settings, store=store)
    limiter = SlidingWindowRateLimiter(
        max_requests=app_settings.rate_limit_requests,
        window_seconds=app_settings.rate_limit_window_seconds,
    )

    app.state.settings = app_settings
    app.state.job_store = store
    app.state.conversion_service = service
    app.state.rate_limiter = limiter

    if app_settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=app_settings.cors_origins,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Content-Type"],
        )

    csp_header = _build_csp(app_settings.adsense.is_live)

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        response.headers.setdefault("Content-Security-Policy", csp_header)
        if app_settings.force_https_headers:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response

    register_exception_handlers(app)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.include_router(api.router)
    app.include_router(pages.router)
    return app


app = create_app()
