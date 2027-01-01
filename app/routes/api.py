"""
REST API endpoints for HEIC2ANY image conversion and ephemeral downloads.
"""

from __future__ import annotations

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse

from app.errors import NotFoundError
from app.security import get_client_ip, sanitize_display_filename
from converter import WEB_INPUT_EXTENSIONS, is_avif_supported

router = APIRouter(prefix="/api", tags=["api"])


@router.get("/health")
async def health_check(request: Request) -> dict[str, object]:
    """Service health endpoint for hosting monitors."""
    settings = request.app.state.settings
    return {
        "status": "ok",
        "service": settings.app_name,
        "avif_supported": is_avif_supported(),
        "retention_minutes": settings.retention_minutes,
    }


@router.get("/config")
async def public_config(request: Request) -> dict[str, object]:
    """Expose safe, non-sensitive public configuration to the frontend."""
    settings = request.app.state.settings
    service = request.app.state.conversion_service
    return {
        "app_name": settings.app_name,
        "max_file_size_mb": settings.max_file_size_mb,
        "max_batch_size": settings.max_batch_size,
        "default_quality": settings.default_quality,
        "retention_minutes": settings.retention_minutes,
        "input_extensions": list(WEB_INPUT_EXTENSIONS),
        "output_formats": list(service.output_formats.keys()),
        "avif_supported": is_avif_supported(),
    }


@router.post("/convert")
async def convert_images_endpoint(
    request: Request,
    files: list[UploadFile] = File(...),
    output_format: str = Form("JPG"),
    quality: int = Form(92),
    compress: bool = Form(False),
    max_width: int = Form(0),
    job_id: str = Form(""),
) -> dict[str, object]:
    """
    Validate, convert/compress, and stage uploaded images.
    Supports optional ``job_id`` so clients can upload unlimited images one-by-one
    into a single shared batch for ZIP download without hitting server timeouts.
    """
    settings = request.app.state.settings
    limiter = request.app.state.rate_limiter
    client_ip = get_client_ip(request, trust_proxy_headers=settings.trust_proxy_headers)
    limiter.check(f"convert:{client_ip}")

    service = request.app.state.conversion_service
    return await service.process_batch(
        uploads=files,
        output_format=output_format,
        quality=quality,
        compress=compress,
        max_width=max_width if max_width > 0 else None,
        existing_job_id=job_id or None,
    )


@router.get("/download/{job_id}/{file_id}")
async def download_converted_file(
    request: Request,
    job_id: str,
    file_id: str,
) -> FileResponse:
    """Download a single converted image as an attachment."""
    store = request.app.state.job_store
    record = store.get_file(job_id, file_id)
    if record is None:
        raise NotFoundError(
            "This file has expired or been deleted. Please convert your image again."
        )

    safe_name = sanitize_display_filename(record.download_name, fallback="converted")
    return FileResponse(
        path=record.stored_path,
        media_type=record.media_type,
        filename=safe_name,
        headers={
            "Cache-Control": "no-store, private",
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/preview/{job_id}/{file_id}")
async def preview_converted_file(
    request: Request,
    job_id: str,
    file_id: str,
) -> FileResponse:
    """Serve a converted image inline for client thumbnail preview."""
    store = request.app.state.job_store
    record = store.get_file(job_id, file_id)
    if record is None:
        raise NotFoundError("Preview not available or expired.")

    return FileResponse(
        path=record.stored_path,
        media_type=record.media_type,
        headers={
            "Cache-Control": "no-store, private",
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/download-zip/{job_id}")
async def download_job_zip(request: Request, job_id: str) -> FileResponse:
    """Bundle all converted files in a job into a downloadable ZIP archive."""
    store = request.app.state.job_store
    job = store.get_job(job_id)
    if job is None or not job.files:
        raise NotFoundError(
            "This batch has expired or been deleted. Please convert your images again."
        )

    zip_path = store.build_zip(job)
    if zip_path is None:
        raise NotFoundError("No converted files are available for download.")

    zip_name = f"HEIC2ANY-{job.output_format.lower()}-images.zip"
    return FileResponse(
        path=zip_path,
        media_type="application/zip",
        filename=zip_name,
        headers={
            "Cache-Control": "no-store, private",
            "Content-Disposition": f'attachment; filename="{zip_name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/jobs/{job_id}")
async def delete_job_now(request: Request, job_id: str) -> dict[str, object]:
    """Allow users to permanently delete their converted files immediately."""
    store = request.app.state.job_store
    deleted = store.delete_job(job_id)
    return {
        "success": True,
        "deleted": deleted,
        "message": (
            "Your temporary files have been permanently deleted."
            if deleted
            else "No active files found (already deleted or expired)."
        ),
    }
