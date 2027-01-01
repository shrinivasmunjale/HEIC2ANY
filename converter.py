"""
HEIC/HEIF image conversion backend module.

All image decoding and encoding happens strictly locally using Pillow and
pillow-heif. No data is ever uploaded or sent to external services.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Callable, Iterable

from PIL import Image, ImageOps, UnidentifiedImageError, features

try:
    import pillow_heif

    HEIF_IMPORT_ERROR: Exception | None = None
except ImportError as exc:
    pillow_heif = None  # type: ignore[assignment]
    HEIF_IMPORT_ERROR = exc


# File extensions accepted as HEIC/HEIF inputs (lowercase) — preserved for desktop app
SUPPORTED_INPUT_EXTENSIONS: tuple[str, ...] = (
    ".heic",
    ".heif",
    ".heics",
    ".heifs",
    ".hif",
)

# Extended input extensions supported by the HEIC2ANY web SaaS engine
WEB_INPUT_EXTENSIONS: tuple[str, ...] = (
    ".heic",
    ".heif",
    ".heics",
    ".heifs",
    ".hif",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
)

# Mapping from user-facing format labels to (Pillow format name, file extension)
# Kept as JPG/PNG/WEBP so the existing desktop Tkinter app remains unchanged.
OUTPUT_FORMATS: dict[str, tuple[str, str]] = {
    "JPG": ("JPEG", ".jpg"),
    "PNG": ("PNG", ".png"),
    "WEBP": ("WEBP", ".webp"),
}


def is_avif_supported() -> bool:
    """Return True if the installed Pillow build supports AVIF encoding."""
    try:
        return bool(features.check("avif"))
    except Exception:
        return False


def get_web_output_formats() -> dict[str, tuple[str, str]]:
    """Return all output formats supported by the web SaaS backend."""
    formats: dict[str, tuple[str, str]] = {
        "JPG": ("JPEG", ".jpg"),
        "JPEG": ("JPEG", ".jpeg"),
        "PNG": ("PNG", ".png"),
        "WEBP": ("WEBP", ".webp"),
    }
    if is_avif_supported():
        formats["AVIF"] = ("AVIF", ".avif")
    return formats


WEB_OUTPUT_FORMATS: dict[str, tuple[str, str]] = get_web_output_formats()

DEFAULT_QUALITY = 95

_heif_registered = False


def ensure_heif_support() -> None:
    """Register the pillow-heif opener with Pillow once."""
    global _heif_registered
    if _heif_registered:
        return
    if pillow_heif is None:
        raise RuntimeError(
            "The 'pillow-heif' package is not installed. "
            "Install dependencies with: pip install -r requirements.txt"
        ) from HEIF_IMPORT_ERROR
    pillow_heif.register_heif_opener()
    _heif_registered = True


@dataclass
class ConversionResult:
    """Outcome of converting a single image file."""

    source_path: Path
    output_path: Path | None
    success: bool
    input_size: int = 0
    output_size: int = 0
    width: int = 0
    height: int = 0
    error_message: str = ""


def format_file_size(num_bytes: int) -> str:
    """Format a byte count into a human-readable string (e.g. '2.4 MB')."""
    if num_bytes < 0:
        return "0 B"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.1f} {unit}" if size < 100 else f"{size:.0f} {unit}"
        size /= 1024.0
    return f"{size:.1f} GB"


def is_supported_heic(path: str | Path) -> bool:
    """Return True if the path has a supported HEIC/HEIF extension."""
    return Path(path).suffix.lower() in SUPPORTED_INPUT_EXTENSIONS


def collect_heic_files(
    paths: Iterable[str | Path],
    recursive: bool = True,
) -> tuple[list[Path], list[Path]]:
    """
    Expand files and folders into supported HEIC/HEIF paths and skipped paths.

    Returns:
        (supported_files, unsupported_files) with duplicates removed while
        preserving insertion order.
    """
    supported: list[Path] = []
    unsupported: list[Path] = []
    seen: set[str] = set()

    def _add(candidate: Path, from_folder: bool = False) -> None:
        try:
            key = str(candidate.resolve()).casefold()
        except OSError:
            key = str(candidate).casefold()
        if key in seen:
            return
        seen.add(key)

        if is_supported_heic(candidate):
            supported.append(candidate)
        elif not from_folder:
            unsupported.append(candidate)

    for raw_path in paths:
        if not raw_path:
            continue
        path = Path(raw_path)
        if not path.exists():
            unsupported.append(path)
            continue

        if path.is_dir():
            iterator = path.rglob("*") if recursive else path.iterdir()
            try:
                children = sorted(
                    (child for child in iterator if child.is_file()),
                    key=lambda p: str(p).casefold(),
                )
            except OSError:
                continue
            for child in children:
                _add(child, from_folder=True)
        elif path.is_file():
            _add(path, from_folder=False)

    return supported, unsupported


def normalize_color_mode(image: Image.Image, pillow_format: str) -> Image.Image:
    """
    Convert an image to a color mode compatible with the target format.

    - JPEG does not support transparency, so RGBA/LA/palette images with alpha
      are composited onto a clean white RGB background.
    - PNG preserves transparency (RGBA/LA) and grayscale modes when present.
    - WEBP preserves RGB and RGBA cleanly.
    """
    fmt = pillow_format.upper()
    mode = image.mode

    has_transparency = mode in ("RGBA", "LA", "PA") or (
        mode == "P" and "transparency" in image.info
    )

    if fmt == "JPEG":
        if has_transparency:
            rgba = image.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            return background
        if mode != "RGB":
            return image.convert("RGB")
        return image

    if fmt == "PNG":
        if has_transparency:
            if mode in ("RGBA", "LA"):
                return image
            return image.convert("RGBA")
        if mode in ("RGB", "L", "I;16"):
            return image
        if mode == "1":
            return image
        return image.convert("RGB")

    if fmt == "WEBP":
        if has_transparency:
            return image if mode == "RGBA" else image.convert("RGBA")
        if mode == "RGB":
            return image
        return image.convert("RGB")

    if fmt == "AVIF":
        if has_transparency:
            return image if mode == "RGBA" else image.convert("RGBA")
        if mode == "RGB":
            return image
        return image.convert("RGB")

    return image.convert("RGB") if mode != "RGB" else image


def resolve_output_path(
    source_path: Path,
    output_format: str,
    output_dir: Path | None = None,
    overwrite: bool = False,
    format_map: dict[str, tuple[str, str]] | None = None,
) -> Path:
    """
    Determine the destination file path, avoiding silent overwrites by default.
    """
    available_formats = format_map if format_map is not None else OUTPUT_FORMATS
    fmt_key = output_format.upper()
    if fmt_key not in available_formats:
        raise ValueError(f"Unsupported output format: {output_format}")

    _, extension = available_formats[fmt_key]
    target_dir = output_dir if output_dir is not None else source_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    candidate = target_dir / f"{source_path.stem}{extension}"
    if overwrite or not candidate.exists():
        return candidate

    counter = 1
    while True:
        candidate = target_dir / f"{source_path.stem} ({counter}){extension}"
        if not candidate.exists():
            return candidate
        counter += 1


def _resize_to_max_dimension(image: Image.Image, max_width: int | None) -> Image.Image:
    """Downscale image proportionally so its longest side fits within max_width."""
    if not max_width or max_width <= 0:
        return image
    width, height = image.size
    longest = max(width, height)
    if longest <= max_width:
        return image
    scale = max_width / float(longest)
    new_size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def _compress_png_if_needed(
    image: Image.Image, quality: int, compress: bool
) -> Image.Image:
    """
    Apply palette quantization for strong PNG compression when requested.
    Preserves transparency cleanly using FASTOCTREE for RGBA images.
    """
    if not (compress and quality <= 75) and quality > 75:
        return image
    if quality > 75:
        return image
    colors = 256 if quality >= 55 else (128 if quality >= 35 else 64)
    try:
        if image.mode == "RGBA":
            return image.quantize(colors=colors, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.FLOYDSTEINBERG)
        if image.mode == "RGB":
            return image.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG)
    except Exception:
        return image
    return image


def _build_save_kwargs(
    pillow_format: str,
    quality: int,
    exif_bytes: bytes | None,
    icc_profile: bytes | None,
    compress: bool = False,
) -> dict[str, object]:
    """Build high-quality or size-optimized Pillow save options."""
    clamped_quality = max(1, min(100, int(quality)))
    kwargs: dict[str, object] = {}

    if pillow_format == "JPEG":
        kwargs["quality"] = clamped_quality
        kwargs["optimize"] = True
        kwargs["progressive"] = True
        # Preserve full chroma detail only at high quality when not aggressively compressing
        if clamped_quality >= 90 and not compress:
            kwargs["subsampling"] = 0
    elif pillow_format == "PNG":
        kwargs["compress_level"] = 9 if compress or clamped_quality < 90 else 6
        kwargs["optimize"] = True
    elif pillow_format == "WEBP":
        kwargs["quality"] = clamped_quality
        kwargs["method"] = 6
        if clamped_quality == 100 and not compress:
            kwargs["lossless"] = True
    elif pillow_format == "AVIF":
        kwargs["quality"] = clamped_quality
        kwargs["speed"] = 6

    if exif_bytes:
        kwargs["exif"] = exif_bytes
    if icc_profile:
        kwargs["icc_profile"] = icc_profile

    return kwargs


def convert_image(
    source_path: str | Path,
    output_format: str = "JPG",
    output_dir: str | Path | None = None,
    quality: int = DEFAULT_QUALITY,
    overwrite: bool = False,
    allowed_extensions: tuple[str, ...] | None = None,
    format_map: dict[str, tuple[str, str]] | None = None,
    output_stem: str | None = None,
    max_width: int | None = None,
    compress: bool = False,
) -> ConversionResult:
    """
    Convert a single image locally using Pillow and pillow-heif.

    By default, accepts HEIC/HEIF inputs and JPG/PNG/WEBP outputs so the desktop
    app behaves identically. Pass ``allowed_extensions`` and ``format_map`` for
    extended web conversions (JPEG, AVIF, and JPG/PNG/WEBP inputs).
    """
    src = Path(source_path)
    input_size = 0
    valid_extensions = (
        allowed_extensions if allowed_extensions is not None else SUPPORTED_INPUT_EXTENSIONS
    )
    available_formats = format_map if format_map is not None else OUTPUT_FORMATS

    try:
        ensure_heif_support()
    except RuntimeError as exc:
        return ConversionResult(
            source_path=src,
            output_path=None,
            success=False,
            error_message=str(exc),
        )

    if not src.exists():
        return ConversionResult(
            source_path=src,
            output_path=None,
            success=False,
            error_message="File not found.",
        )

    try:
        input_size = src.stat().st_size
    except OSError:
        input_size = 0

    if src.suffix.lower() not in valid_extensions:
        return ConversionResult(
            source_path=src,
            output_path=None,
            success=False,
            input_size=input_size,
            error_message=f"Unsupported file type: {src.suffix or '(no extension)'}",
        )

    fmt_key = output_format.upper()
    if fmt_key not in available_formats:
        return ConversionResult(
            source_path=src,
            output_path=None,
            success=False,
            input_size=input_size,
            error_message=f"Unsupported output format: {output_format}",
        )

    pillow_format, _ = available_formats[fmt_key]
    dest_dir = Path(output_dir) if output_dir else None
    out_path: Path | None = None

    try:
        with Image.open(src) as raw_img:
            raw_img.load()

            # Preserve orientation and metadata before any color conversion
            transposed = ImageOps.exif_transpose(raw_img)
            exif_bytes = transposed.info.get("exif")
            icc_profile = raw_img.info.get("icc_profile") or transposed.info.get(
                "icc_profile"
            )

            # Reset EXIF orientation tag safely using Pillow's Exif object if present
            if exif_bytes:
                try:
                    exif_obj = transposed.getexif()
                    if 274 in exif_obj:  # 274 = Orientation
                        exif_obj[274] = 1
                        exif_bytes = exif_obj.tobytes()
                except Exception:
                    # Keep original EXIF bytes or let fallback handle malformed EXIF
                    pass

            prepared = normalize_color_mode(transposed, pillow_format)
            if max_width:
                prepared = _resize_to_max_dimension(prepared, max_width)
            if pillow_format == "PNG" and compress:
                prepared = _compress_png_if_needed(prepared, quality, compress=True)
            width, height = prepared.size

            name_source = src.with_name(f"{output_stem}{src.suffix}") if output_stem else src
            out_path = resolve_output_path(
                source_path=name_source,
                output_format=fmt_key,
                output_dir=dest_dir,
                overwrite=overwrite,
                format_map=available_formats,
            )

            save_kwargs = _build_save_kwargs(
                pillow_format=pillow_format,
                quality=quality,
                exif_bytes=exif_bytes,
                icc_profile=icc_profile,
                compress=compress,
            )

            try:
                prepared.save(out_path, format=pillow_format, **save_kwargs)
            except (OSError, ValueError, TypeError):
                # Some HEIC files contain malformed EXIF tags that break writers.
                # Retry without EXIF while keeping quality and ICC color profile.
                if "exif" in save_kwargs:
                    save_kwargs.pop("exif", None)
                    prepared.save(out_path, format=pillow_format, **save_kwargs)
                else:
                    raise

            output_size = out_path.stat().st_size if out_path.exists() else 0

            return ConversionResult(
                source_path=src,
                output_path=out_path,
                success=True,
                input_size=input_size,
                output_size=output_size,
                width=width,
                height=height,
            )

    except UnidentifiedImageError:
        _safe_unlink(out_path)
        return ConversionResult(
            source_path=src,
            output_path=None,
            success=False,
            input_size=input_size,
            error_message="Corrupted or unrecognized HEIC/HEIF image.",
        )
    except PermissionError:
        return ConversionResult(
            source_path=src,
            output_path=None,
            success=False,
            input_size=input_size,
            error_message="Permission denied reading file or writing output folder.",
        )
    except OSError as exc:
        _safe_unlink(out_path)
        return ConversionResult(
            source_path=src,
            output_path=None,
            success=False,
            input_size=input_size,
            error_message=f"Image I/O error: {exc}",
        )
    except Exception as exc:
        _safe_unlink(out_path)
        return ConversionResult(
            source_path=src,
            output_path=None,
            success=False,
            input_size=input_size,
            error_message=f"Unexpected error: {exc}",
        )


def _safe_unlink(path: Path | None) -> None:
    """Remove a partially written output file if an error occurred."""
    if path is None:
        return
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def convert_batch(
    paths: Iterable[str | Path],
    output_format: str = "JPG",
    output_dir: str | Path | None = None,
    quality: int = DEFAULT_QUALITY,
    overwrite: bool = False,
    on_start: Callable[[int, int, Path], None] | None = None,
    on_complete: Callable[[int, int, ConversionResult], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[ConversionResult]:
    """
    Convert multiple HEIC/HEIF images sequentially with optional callbacks.

    Callbacks are invoked directly on the calling thread; GUI callers should
    marshal UI updates onto the main Tkinter thread.
    """
    file_list = [Path(p) for p in paths]
    total = len(file_list)
    results: list[ConversionResult] = []

    for index, path in enumerate(file_list):
        if cancel_event is not None and cancel_event.is_set():
            break

        if on_start is not None:
            on_start(index, total, path)

        result = convert_image(
            source_path=path,
            output_format=output_format,
            output_dir=output_dir,
            quality=quality,
            overwrite=overwrite,
        )
        results.append(result)

        if on_complete is not None:
            on_complete(index, total, result)

    return results
