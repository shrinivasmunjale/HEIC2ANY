"""
Server-rendered HTML pages and SEO / AdSense utility routes for HEIC2ANY.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.templating import Jinja2Templates

from converter import is_avif_supported

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter(tags=["pages"])


def _base_context(request: Request, **extra: object) -> dict[str, object]:
    settings = request.app.state.settings
    service = request.app.state.conversion_service
    ctx: dict[str, object] = {
        "request": request,
        "settings": settings,
        "adsense": settings.adsense,
        "output_formats": list(service.output_formats.keys()),
        "avif_supported": is_avif_supported(),
        "current_year": datetime.now(timezone.utc).year,
        "canonical_url": f"{settings.site_url}{request.url.path}",
    }
    ctx.update(extra)
    return ctx


@router.get("/", response_class=HTMLResponse)
async def home_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context=_base_context(
            request,
            page_title="HEIC2ANY — Free Online HEIC to JPG, PNG, WEBP & AVIF Converter",
            meta_description=(
                "Convert iPhone HEIC & HEIF photos to JPG, PNG, WEBP, or AVIF online for free. "
                "Fast batch conversion, mobile & Android friendly, no signup, automatic file deletion."
            ),
            active_page="home",
        ),
    )


@router.get("/supported-formats", response_class=HTMLResponse)
async def formats_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="formats.html",
        context=_base_context(
            request,
            page_title="Supported Formats — HEIC, HEIF, JPG, PNG, WEBP & AVIF | HEIC2ANY",
            meta_description=(
                "Explore all image formats supported by HEIC2ANY including HEIC to JPG, HEIC to PNG, "
                "HEIC to WEBP, HEIC to AVIF, and cross-format conversions."
            ),
            active_page="formats",
        ),
    )


@router.get("/about", response_class=HTMLResponse)
async def about_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="about.html",
        context=_base_context(
            request,
            page_title="About Us | HEIC2ANY",
            meta_description=(
                "Learn how HEIC2ANY helps iPhone, Android, and Windows users solve HEIC photo "
                "compatibility quickly, privately, and completely free."
            ),
            active_page="about",
        ),
    )


@router.get("/contact", response_class=HTMLResponse)
async def contact_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="contact.html",
        context=_base_context(
            request,
            page_title="Contact | HEIC2ANY",
            meta_description=(
                "Get in touch with the HEIC2ANY team for support, feedback, privacy questions, "
                "or advertising inquiries."
            ),
            active_page="contact",
        ),
    )


@router.get("/privacy", response_class=HTMLResponse)
async def privacy_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="privacy.html",
        context=_base_context(
            request,
            page_title="Privacy Policy | HEIC2ANY",
            meta_description=(
                "Read the HEIC2ANY Privacy Policy covering automatic file deletion, cookies, "
                "and Google AdSense advertising practices."
            ),
            active_page="privacy",
        ),
    )


@router.get("/terms", response_class=HTMLResponse)
async def terms_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="terms.html",
        context=_base_context(
            request,
            page_title="Terms and Conditions | HEIC2ANY",
            meta_description="Terms and conditions for using the free HEIC2ANY online image converter.",
            active_page="terms",
        ),
    )


@router.get("/robots.txt", response_class=PlainTextResponse)
async def robots_txt(request: Request) -> PlainTextResponse:
    settings = request.app.state.settings
    content = (
        "User-agent: Mediapartners-Google\n"
        "Allow: /\n\n"
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        f"Sitemap: {settings.site_url}/sitemap.xml\n"
    )
    return PlainTextResponse(
        content=content,
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/sitemap.xml")
async def sitemap_xml(request: Request) -> Response:
    settings = request.app.state.settings
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    routes = [
        ("/", "1.0", "weekly"),
        ("/supported-formats", "0.8", "monthly"),
        ("/about", "0.6", "monthly"),
        ("/contact", "0.5", "monthly"),
        ("/privacy", "0.4", "monthly"),
        ("/terms", "0.4", "monthly"),
    ]
    items = "\n".join(
        f"""  <url>
    <loc>{settings.site_url}{path}</loc>
    <lastmod>{today}</lastmod>
    <changefreq>{freq}</changefreq>
    <priority>{priority}</priority>
  </url>"""
        for path, priority, freq in routes
    )
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{items}
</urlset>
"""
    return Response(
        content=xml,
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/ads.txt", response_class=PlainTextResponse)
async def ads_txt(request: Request) -> PlainTextResponse:
    """Serve Google AdSense ads.txt file dynamically from environment config."""
    settings = request.app.state.settings
    return PlainTextResponse(
        content=settings.adsense.ads_txt_content(),
        headers={"Cache-Control": "public, max-age=3600"},
    )
