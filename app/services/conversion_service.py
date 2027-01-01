"""
Async-friendly image conversion service wrapping the existing converter.py engine.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import uuid

from fastapi import UploadFile
from PIL import Image

from app.config import Settings
from app.errors import PayloadTooLargeError, ValidationAppError
from app.security import (
    ensure_within_directory,
    safe_output_stem,
    sanitize_display_filename,
    validate_uploaded_image,
)
from app.storage import EphemeralJobStore, JobRecord, StoredFileRecord
from converter import (
    WEB_INPUT_EXTENSIONS,
    convert_image,
    format_file_size,
    get_web_output_formats,
)

FORMAT_MIME_TYPES: dict[str, str] = {
    "JPG": "image/jpeg",
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "AVIF": "image/avif",
}


@dataclass
class UploadedItem:
    """Validated file staged in the job's ephemeral inputs directory."""

    original_name: str
    staged_path: Path
    original_size: int
    output_stem: str


class ConversionService:
    """Coordinates validation, conversion via converter.py, and immediate input deletion."""

    def __init__(self, settings: Settings, store: EphemeralJobStore) -> None:
        self.settings = settings
        self.store = store
        self.executor = ThreadPoolExecutor(
            max_workers=settings.max_workers,
            thread_name_prefix="heic2any-worker",
        )
        self.output_formats = get_web_output_formats()

    def shutdown(self) -> None:
        self.executor.shutdown(wait=False, cancel_futures=False)

    async def process_batch(
        self,
        uploads: list[UploadFile],
        output_format: str,
        quality: int,
        compress: bool = False,
        max_width: int | None = None,
        existing_job_id: str | None = None,
    ) -> dict[str, object]:
        fmt_key = output_format.strip().upper()
        keep_original = fmt_key == "ORIGINAL"
        if not keep_original and fmt_key not in self.output_formats:
            allowed = ", ".join(self.output_formats.keys())
            raise ValidationAppError(
                f"Unsupported output format '{output_format}'. Choose one of: {allowed}, or ORIGINAL."
            )

        if not uploads:
            raise ValidationAppError("Please upload at least one image to process.")

        if self.settings.max_batch_size > 0 and len(uploads) > self.settings.max_batch_size:
            raise ValidationAppError(
                f"Batch limit exceeded. You can process up to {self.settings.max_batch_size} images at once."
            )

        clamped_quality = max(10, min(100, int(quality)))
        safe_max_width = int(max_width) if max_width and max_width > 0 else None

        job: JobRecord | None = None
        reused_job = False
        if existing_job_id:
            job = self.store.get_job(existing_job_id.strip())
            reused_job = job is not None

        if job is None:
            job = self.store.create_job("MIXED" if keep_original else fmt_key)

        results_payload: list[dict[str, object]] = []
        succeeded = 0
        failed = 0

        try:
            for upload in uploads:
                item_result = await self._process_single(
                    job=job,
                    upload=upload,
                    output_format=fmt_key,
                    quality=clamped_quality,
                    compress=compress,
                    max_width=safe_max_width,
                )
                results_payload.append(item_result)
                if item_result["success"]:
                    succeeded += 1
                else:
                    failed += 1
        finally:
            # Uploaded original files are deleted immediately after conversion.
            self.store.delete_job_inputs(job)
            for upload in uploads:
                try:
                    await upload.close()
                except Exception:
                    pass

        # If every file failed and this wasn't an existing job, remove empty dir right away.
        if succeeded == 0 and not reused_job and not job.files:
            self.store.delete_job(job.job_id)

        has_outputs = bool(job.files)
        return {
            "success": succeeded > 0,
            "job_id": job.job_id if has_outputs else None,
            "output_format": fmt_key,
            "quality": clamped_quality,
            "compress": compress,
            "max_width": safe_max_width,
            "retention_seconds": self.settings.file_retention_seconds,
            "retention_minutes": self.settings.retention_minutes,
            "zip_url": f"/api/download-zip/{job.job_id}" if has_outputs else None,
            "summary": {
                "total": len(uploads),
                "succeeded": succeeded,
                "failed": failed,
            },
            "files": results_payload,
        }

    async def _process_single(
        self,
        job: JobRecord,
        upload: UploadFile,
        output_format: str,
        quality: int,
        compress: bool = False,
        max_width: int | None = None,
    ) -> dict[str, object]:
        display_name = sanitize_display_filename(upload.filename, fallback="image")
        stem = safe_output_stem(display_name, fallback="converted")

        # Read with a strict byte ceiling (+1 byte) so oversized files fail fast.
        try:
            data = await upload.read(self.settings.max_file_size_bytes + 1)
        except Exception:
            return _failed_item(display_name, 0, "Could not read uploaded file.")

        if len(data) > self.settings.max_file_size_bytes:
            return _failed_item(
                display_name,
                len(data),
                f"File exceeds the {self.settings.max_file_size_mb} MB upload limit.",
            )

        is_valid, canonical_ext, error_msg = validate_uploaded_image(
            filename=display_name,
            content_type=upload.content_type,
            data=data,
            max_file_size_bytes=self.settings.max_file_size_bytes,
            max_image_pixels=self.settings.max_image_pixels,
        )
        if not is_valid:
            return _failed_item(display_name, len(data), error_msg)

        # Resolve target format when compressing while keeping the original format
        resolved_format = output_format
        if resolved_format == "ORIGINAL":
            ext_to_fmt = {
                ".jpg": "JPG",
                ".jpeg": "JPEG",
                ".png": "PNG",
                ".webp": "WEBP",
                ".avif": "AVIF" if "AVIF" in self.output_formats else "WEBP",
                ".heic": "JPG",
                ".heif": "JPG",
            }
            resolved_format = ext_to_fmt.get(canonical_ext, "JPG")

        file_id = uuid.uuid4().hex
        inputs_dir = job.job_dir / "inputs"
        inputs_dir.mkdir(parents=True, exist_ok=True)
        staged_input = ensure_within_directory(
            inputs_dir,
            inputs_dir / f"{file_id}{canonical_ext}",
        )
        output_dir = job.job_dir / "outputs"
        output_dir.mkdir(parents=True, exist_ok=True)

        try:
            staged_input.write_bytes(data)
            del data  # Free RAM promptly before decoding large photos
        except OSError:
            return _failed_item(display_name, 0, "Temporary storage error.")

        # Execute CPU-bound conversion in the thread pool
        loop = asyncio.get_running_loop()
        old_max = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = self.settings.max_image_pixels
        try:
            result = await loop.run_in_executor(
                self.executor,
                lambda: convert_image(
                    source_path=staged_input,
                    output_format=resolved_format,
                    output_dir=output_dir,
                    quality=quality,
                    overwrite=True,
                    allowed_extensions=WEB_INPUT_EXTENSIONS,
                    format_map=self.output_formats,
                    output_stem=file_id,
                    max_width=max_width,
                    compress=compress,
                ),
            )
        finally:
            Image.MAX_IMAGE_PIXELS = old_max
            # Delete this individual source file immediately
            try:
                staged_input.unlink(missing_ok=True)
            except OSError:
                pass

        if not result.success or result.output_path is None:
            return _failed_item(
                display_name,
                result.input_size,
                result.error_message or "Image conversion failed.",
            )

        _, target_ext = self.output_formats[resolved_format]
        download_name = f"{stem}{target_ext}"
        media_type = FORMAT_MIME_TYPES.get(resolved_format, "application/octet-stream")

        record = StoredFileRecord(
            file_id=file_id,
            stored_path=result.output_path,
            download_name=download_name,
            media_type=media_type,
            original_name=display_name,
            original_size=result.input_size,
            converted_size=result.output_size,
            width=result.width,
            height=result.height,
        )
        job.files[file_id] = record

        savings_pct = 0
        if result.input_size > 0:
            savings_pct = round(
                ((result.input_size - result.output_size) / result.input_size) * 100
            )

        return {
            "success": True,
            "file_id": file_id,
            "original_name": display_name,
            "download_name": download_name,
            "output_format": resolved_format,
            "original_size": result.input_size,
            "original_size_label": format_file_size(result.input_size),
            "converted_size": result.output_size,
            "converted_size_label": format_file_size(result.output_size),
            "size_change_percent": savings_pct,
            "width": result.width,
            "height": result.height,
            "download_url": f"/api/download/{job.job_id}/{file_id}",
            "preview_url": f"/api/preview/{job.job_id}/{file_id}",
            "error": None,
        }


def _failed_item(original_name: str, original_size: int, message: str) -> dict[str, object]:
    return {
        "success": False,
        "file_id": None,
        "original_name": original_name,
        "download_name": None,
        "output_format": None,
        "original_size": original_size,
        "original_size_label": format_file_size(original_size),
        "converted_size": 0,
        "converted_size_label": "0 B",
        "size_change_percent": 0,
        "width": 0,
        "height": 0,
        "download_url": None,
        "preview_url": None,
        "error": message,
    }
