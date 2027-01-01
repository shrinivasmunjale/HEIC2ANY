"""
Comprehensive automated tests for HEIC2ANY SaaS & backward-compatible desktop engine.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import sys
import tempfile
import time
import unittest
import zipfile

from fastapi.testclient import TestClient
from PIL import Image

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import AdSenseConfig, Settings
from converter import convert_image, ensure_heif_support, is_avif_supported
from web import create_app


def _make_image_bytes(fmt: str, size: tuple[int, int] = (80, 60), mode: str = "RGB", exif_orientation: int | None = None) -> bytes:
    ensure_heif_support()
    color = (37, 99, 235, 180) if mode == "RGBA" else (37, 99, 235)
    img = Image.new(mode, size, color)
    buf = BytesIO()
    kwargs = {}
    if exif_orientation is not None:
        exif = Image.Exif()
        exif[274] = exif_orientation
        kwargs["exif"] = exif.tobytes()
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


class Heic2AnySaasTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.settings = Settings(
            site_url="https://heic2any.example",
            contact_email="hello@heic2any.example",
            temp_storage_dir=Path(self.tmp_dir.name) / "jobs",
            file_retention_seconds=120,
            cleanup_interval_seconds=60,
            max_file_size_mb=2,
            max_batch_size=5,
            rate_limit_requests=50,
            rate_limit_window_seconds=60,
            adsense=AdSenseConfig(
                enabled=True,
                client_id="ca-pub-1234567890123456",
                slot_top="1111111111",
                slot_result="2222222222",
                slot_mid="3333333333",
                slot_footer="4444444444",
                test_mode=True,
            ),
        )
        self.app = create_app(self.settings)
        self.client_ctx = TestClient(self.app)
        self.client = self.client_ctx.__enter__()

    def tearDown(self) -> None:
        self.client_ctx.__exit__(None, None, None)
        self.tmp_dir.cleanup()

    def test_pages_seo_and_adsense_rendering(self) -> None:
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("HEIC2ANY", home.text)
        self.assertIn("Received an HEIC photo on Android?", home.text)
        self.assertIn("ca-pub-1234567890123456", home.text)
        self.assertIn("adsbygoogle.js", home.text)
        self.assertIn('data-adtest="on"', home.text)
        self.assertIn("FAQPage", home.text)
        self.assertEqual(home.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(home.headers.get("x-frame-options"), "DENY")

        for route in ("/supported-formats", "/about", "/contact", "/privacy", "/terms"):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200, route)

        ads_txt = self.client.get("/ads.txt")
        self.assertEqual(ads_txt.status_code, 200)
        self.assertIn("google.com, pub-1234567890123456, DIRECT, f08c47fec0942fa0", ads_txt.text)

        robots = self.client.get("/robots.txt")
        self.assertEqual(robots.status_code, 200)
        self.assertIn("Sitemap: https://heic2any.example/sitemap.xml", robots.text)

        sitemap = self.client.get("/sitemap.xml")
        self.assertEqual(sitemap.status_code, 200)
        self.assertIn("<loc>https://heic2any.example/supported-formats</loc>", sitemap.text)

    def test_heic_to_jpg_png_webp_avif_and_zip(self) -> None:
        heic_bytes = _make_image_bytes("HEIF", size=(100, 60), mode="RGB", exif_orientation=6)
        png_bytes = _make_image_bytes("PNG", size=(80, 80), mode="RGBA")

        # HEIC -> JPG (verifies EXIF transposition)
        resp = self.client.post(
            "/api/convert",
            data={"output_format": "JPG", "quality": "92"},
            files=[("files", ("vacation.heic", heic_bytes, "image/heic"))],
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["summary"]["succeeded"], 1)
        finfo = body["files"][0]
        self.assertEqual(finfo["width"], 60)
        self.assertEqual(finfo["height"], 100)

        # Verify uploaded original inputs folder was deleted immediately
        job_id = body["job_id"]
        inputs_dir = self.settings.temp_storage_dir / job_id / "inputs"
        self.assertFalse(inputs_dir.exists())

        # Download single converted file
        dl = self.client.get(finfo["download_url"])
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl.headers["content-type"], "image/jpeg")
        with Image.open(BytesIO(dl.content)) as out_im:
            self.assertEqual(out_im.mode, "RGB")
            self.assertEqual(out_im.size, (60, 100))

        # Batch HEIC + RGBA PNG -> WEBP + ZIP download
        batch = self.client.post(
            "/api/convert",
            data={"output_format": "WEBP", "quality": "90"},
            files=[
                ("files", ("photo.HEIC", heic_bytes, "application/octet-stream")),
                ("files", ("graphic.png", png_bytes, "image/png")),
            ],
        )
        self.assertEqual(batch.status_code, 200, batch.text)
        batch_data = batch.json()
        self.assertEqual(batch_data["summary"]["succeeded"], 2)

        zip_resp = self.client.get(batch_data["zip_url"])
        self.assertEqual(zip_resp.status_code, 200)
        self.assertEqual(zip_resp.headers["content-type"], "application/zip")
        with zipfile.ZipFile(BytesIO(zip_resp.content)) as zf:
            names = zf.namelist()
            self.assertEqual(len(names), 2)
            self.assertTrue(all(n.endswith(".webp") for n in names))

        # Manual delete endpoint removes job & files immediately
        del_resp = self.client.delete(f"/api/jobs/{batch_data['job_id']}")
        self.assertEqual(del_resp.status_code, 200)
        self.assertTrue(del_resp.json()["deleted"])
        self.assertEqual(self.client.get(batch_data["zip_url"]).status_code, 404)

        # PNG -> JPG (semi-transparent blue composited cleanly onto white -> lighter RGB)
        png_to_jpg = self.client.post(
            "/api/convert",
            data={"output_format": "JPG", "quality": "90"},
            files=[("files", ("alpha.png", png_bytes, "image/png"))],
        )
        self.assertEqual(png_to_jpg.status_code, 200)
        dl_alpha = self.client.get(png_to_jpg.json()["files"][0]["download_url"])
        with Image.open(BytesIO(dl_alpha.content)) as im_alpha:
            self.assertEqual(im_alpha.mode, "RGB")
            r, g, b = im_alpha.getpixel((0, 0))
            # Expected blend of (37, 99, 235) at alpha=180/255 over white (255, 255, 255)
            self.assertTrue(95 <= r <= 108 and 138 <= g <= 152 and 235 <= b <= 245, (r, g, b))

        # AVIF conversion if encoder supported
        if is_avif_supported():
            avif_resp = self.client.post(
                "/api/convert",
                data={"output_format": "AVIF", "quality": "80"},
                files=[("files", ("pic.heic", heic_bytes, "image/heic"))],
            )
            self.assertEqual(avif_resp.status_code, 200)
            self.assertTrue(avif_resp.json()["success"])

    def test_security_invalid_corrupted_oversized_and_traversal(self) -> None:
        # Fake SVG/script disguised as .jpg
        fake = self.client.post(
            "/api/convert",
            data={"output_format": "PNG", "quality": "90"},
            files=[("files", ("evil.jpg", b"<svg onload=alert(1)></svg>", "image/jpeg"))],
        )
        self.assertEqual(fake.status_code, 200)
        self.assertFalse(fake.json()["success"])
        self.assertEqual(fake.json()["summary"]["failed"], 1)

        # Corrupted HEIC file
        corrupt = self.client.post(
            "/api/convert",
            data={"output_format": "JPG", "quality": "90"},
            files=[("files", ("broken.heic", b"\x00\x00\x00\x18ftypheicbadbytes", "image/heic"))],
        )
        self.assertEqual(corrupt.status_code, 200)
        self.assertFalse(corrupt.json()["success"])

        # Oversized upload (> 2 MB configured in test settings)
        oversized = b"\xff\xd8\xff" + (b"0" * (2 * 1024 * 1024 + 100))
        big_resp = self.client.post(
            "/api/convert",
            data={"output_format": "PNG", "quality": "90"},
            files=[("files", ("huge.jpg", oversized, "image/jpeg"))],
        )
        self.assertEqual(big_resp.status_code, 200)
        self.assertFalse(big_resp.json()["success"])
        self.assertIn("limit", big_resp.json()["files"][0]["error"].lower())

        # Path traversal attempt on download endpoint
        traversal = self.client.get("/api/download/../../etc/passwd")
        self.assertIn(traversal.status_code, (400, 404))

    def test_ttl_auto_deletion(self) -> None:
        store = self.app.state.job_store
        job = store.create_job("JPG")
        out_file = job.job_dir / "outputs" / "sample.jpg"
        out_file.write_bytes(b"temp")
        # Force expiration
        job.expires_at = time.time() - 1
        removed = store.cleanup_expired()
        self.assertEqual(removed, 1)
        self.assertFalse(job.job_dir.exists())

    def test_unlimited_shared_job_and_compression(self) -> None:
        unlimited_settings = Settings(
            temp_storage_dir=Path(self.tmp_dir.name) / "unlimited_jobs",
            max_batch_size=0,  # Unlimited
            max_file_size_mb=5,
            rate_limit_requests=120,
            rate_limit_window_seconds=60,
        )
        uapp = create_app(unlimited_settings)
        with TestClient(uapp) as uclient:
            home = uclient.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("Unlimited images per batch", home.text)
            self.assertIn('id="compress-toggle"', home.text)
            self.assertIn('data-preset="max"', home.text)

            # Create a noisy-ish larger JPEG and an RGBA PNG
            large_jpg = _make_image_bytes("JPEG", size=(1600, 1200), mode="RGB")
            large_png = _make_image_bytes("PNG", size=(1000, 800), mode="RGBA")
            heic_img = _make_image_bytes("HEIF", size=(1200, 900), mode="RGB")

            # Upload 7 images sequentially (exceeding old batch limit of 5) sharing one job_id
            shared_job_id = ""
            zip_url = ""
            for idx, (fname, data, mime) in enumerate([
                ("a.heic", heic_img, "image/heic"),
                ("b.jpg", large_jpg, "image/jpeg"),
                ("c.png", large_png, "image/png"),
                ("d.heic", heic_img, "image/heic"),
                ("e.jpg", large_jpg, "image/jpeg"),
                ("f.png", large_png, "image/png"),
                ("g.heic", heic_img, "image/heic"),
            ]):
                resp = uclient.post(
                    "/api/convert",
                    data={
                        "output_format": "ORIGINAL",
                        "quality": "55",
                        "compress": "true",
                        "max_width": "800",
                        "job_id": shared_job_id,
                    },
                    files=[("files", (fname, data, mime))],
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                body = resp.json()
                self.assertTrue(body["success"], body)
                if idx == 0:
                    shared_job_id = body["job_id"]
                    self.assertTrue(shared_job_id)
                else:
                    self.assertEqual(body["job_id"], shared_job_id)
                zip_url = body["zip_url"]

                # Confirm max_width=800 downscaled proportionally
                finfo = body["files"][0]
                self.assertLessEqual(max(finfo["width"], finfo["height"]), 800)

            # Confirm all 7 files are inside the single shared ZIP archive
            zresp = uclient.get(zip_url)
            self.assertEqual(zresp.status_code, 200)
            with zipfile.ZipFile(BytesIO(zresp.content)) as zf:
                self.assertEqual(len(zf.namelist()), 7)

    def test_desktop_converter_backward_compatibility(self) -> None:
        heic_bytes = _make_image_bytes("HEIF", size=(40, 40), mode="RGB")
        src = Path(self.tmp_dir.name) / "desktop.heic"
        out = Path(self.tmp_dir.name) / "desktop_out"
        src.write_bytes(heic_bytes)
        result = convert_image(src, output_format="PNG", output_dir=out)
        self.assertTrue(result.success)
        self.assertTrue(result.output_path is not None and result.output_path.exists())


if __name__ == "__main__":
    unittest.main()
