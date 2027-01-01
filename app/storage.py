"""
Ephemeral temporary job storage with automatic background TTL deletion.

Uploaded source files are deleted immediately after conversion finishes.
Converted outputs are retained strictly for the configured retention window
(default: 15 minutes) so users can download individual files or ZIP archives,
then permanently deleted by a background cleanup worker (or earlier via DELETE API).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from pathlib import Path
import shutil
import threading
import time
import uuid
import zipfile

from app.security import ensure_within_directory, is_valid_id

logger = logging.getLogger("heic2any.storage")


@dataclass
class StoredFileRecord:
    """Metadata for a single converted output file inside a job."""

    file_id: str
    stored_path: Path
    download_name: str
    media_type: str
    original_name: str
    original_size: int
    converted_size: int
    width: int
    height: int


@dataclass
class JobRecord:
    """Tracks a batch conversion job and its expiration timestamp."""

    job_id: str
    job_dir: Path
    output_format: str
    created_at: float
    expires_at: float
    files: dict[str, StoredFileRecord] = field(default_factory=dict)


class EphemeralJobStore:
    """Thread-safe temporary file storage with guaranteed TTL cleanup."""

    def __init__(
        self,
        base_dir: Path,
        retention_seconds: int = 900,
        cleanup_interval_seconds: int = 60,
    ) -> None:
        self.base_dir = base_dir.resolve()
        self.retention_seconds = retention_seconds
        self.cleanup_interval_seconds = cleanup_interval_seconds
        self._jobs: dict[str, JobRecord] = {}
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._cleanup_thread: threading.Thread | None = None

    def start(self) -> None:
        """Prepare storage directory, clear stale artifacts, and start sweeper."""
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._purge_orphaned_dirs()

        if self._cleanup_thread is not None and self._cleanup_thread.is_alive():
            return

        self._stop_event.clear()
        self._cleanup_thread = threading.Thread(
            target=self._cleanup_loop,
            name="heic2any-cleanup",
            daemon=True,
        )
        self._cleanup_thread.start()

    def stop(self) -> None:
        """Stop the background cleanup worker."""
        self._stop_event.set()
        if self._cleanup_thread is not None:
            self._cleanup_thread.join(timeout=2.0)

    def create_job(self, output_format: str) -> JobRecord:
        job_id = uuid.uuid4().hex
        job_dir = ensure_within_directory(self.base_dir, self.base_dir / job_id)
        (job_dir / "inputs").mkdir(parents=True, exist_ok=True)
        (job_dir / "outputs").mkdir(parents=True, exist_ok=True)

        now = time.time()
        record = JobRecord(
            job_id=job_id,
            job_dir=job_dir,
            output_format=output_format.upper(),
            created_at=now,
            expires_at=now + self.retention_seconds,
        )
        with self._lock:
            self._jobs[job_id] = record
        return record

    def get_job(self, job_id: str) -> JobRecord | None:
        if not is_valid_id(job_id):
            return None
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if time.time() >= job.expires_at:
                # Expired — schedule removal outside lock
                del self._jobs[job_id]
                expired_dir = job.job_dir
            else:
                return job
        self._remove_dir_quietly(expired_dir)
        return None

    def get_file(self, job_id: str, file_id: str) -> StoredFileRecord | None:
        if not is_valid_id(file_id):
            return None
        job = self.get_job(job_id)
        if job is None:
            return None
        record = job.files.get(file_id)
        if record is None:
            return None
        try:
            ensure_within_directory(job.job_dir / "outputs", record.stored_path)
        except ValueError:
            return None
        if not record.stored_path.exists():
            return None
        return record

    def delete_job_inputs(self, job: JobRecord) -> None:
        """Immediately erase all uploaded source images for a job."""
        self._remove_dir_quietly(job.job_dir / "inputs")

    def delete_job(self, job_id: str) -> bool:
        """Immediately remove a job and all its temporary files."""
        if not is_valid_id(job_id):
            return False
        with self._lock:
            job = self._jobs.pop(job_id, None)
        if job is None:
            candidate = self.base_dir / job_id
            if candidate.exists():
                self._remove_dir_quietly(candidate)
                return True
            return False
        self._remove_dir_quietly(job.job_dir)
        return True

    def build_zip(self, job: JobRecord) -> Path | None:
        """Build a ZIP archive containing all converted outputs for a job."""
        if not job.files:
            return None
        zip_path = ensure_within_directory(
            job.job_dir, job.job_dir / f"heic2any_{job.job_id[:8]}.zip"
        )
        used_names: set[str] = set()

        with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_STORED) as zf:
            for record in job.files.values():
                if not record.stored_path.exists():
                    continue
                arcname = _unique_zip_name(record.download_name, used_names)
                zf.write(record.stored_path, arcname=arcname)
                used_names.add(arcname.casefold())

        return zip_path if zip_path.exists() else None

    def cleanup_expired(self) -> int:
        """Delete all expired jobs and return the number of removed jobs."""
        now = time.time()
        expired: list[JobRecord] = []
        with self._lock:
            for job_id, job in list(self._jobs.items()):
                if now >= job.expires_at:
                    expired.append(self._jobs.pop(job_id))

        for job in expired:
            self._remove_dir_quietly(job.job_dir)

        if expired:
            logger.info("Deleted %d expired conversion job(s).", len(expired))
        return len(expired)

    def _cleanup_loop(self) -> None:
        while not self._stop_event.wait(timeout=self.cleanup_interval_seconds):
            try:
                self.cleanup_expired()
            except Exception as exc:
                logger.warning("Cleanup loop error: %s", exc)

    def _purge_orphaned_dirs(self) -> None:
        """Remove stale leftover directories from prior runs beyond retention."""
        if not self.base_dir.exists():
            return
        cutoff = time.time() - self.retention_seconds
        for child in self.base_dir.iterdir():
            try:
                if child.is_dir() and child.stat().st_mtime < cutoff:
                    self._remove_dir_quietly(child)
            except OSError:
                continue

    @staticmethod
    def _remove_dir_quietly(path: Path) -> None:
        try:
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)
        except OSError as exc:
            logger.warning("Failed to delete temp directory: %s", exc)


def _unique_zip_name(filename: str, used_lower: set[str]) -> str:
    if filename.casefold() not in used_lower:
        return filename
    p = Path(filename)
    counter = 1
    while True:
        candidate = f"{p.stem} ({counter}){p.suffix}"
        if candidate.casefold() not in used_lower:
            return candidate
        counter += 1
