"""Tes Tahap 4 — thumbnail dari MP4 hasil render (video sintetis)."""
import subprocess

import pytest
from PIL import Image

from app import thumbnail as thumb


def test_score_frame_terang_sedang_lebih_tinggi_dari_gelap():
    dark = Image.new("RGB", (100, 100), (10, 10, 10))
    mid = Image.new("RGB", (100, 100), (140, 140, 140))
    # Beri detail pada gambar tengah (pola papan catur kecil).
    px = mid.load()
    for x in range(0, 100, 10):
        for y in range(0, 100, 10):
            if (x + y) % 20 == 0:
                px[x, y] = (200, 200, 200)
    assert thumb.score_frame(mid) > thumb.score_frame(dark)
    assert 0 <= thumb.score_frame(mid) <= 1


def _make_test_video(path, seconds=6):
    proc = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", f"testsrc=duration={seconds}:size=1080x1920:rate=10",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    return path


def test_generate_3_varian_dari_mp4_render(tmp_path):
    video = _make_test_video(tmp_path / "clip.mp4")
    out_dir = tmp_path / "thumbs"
    variants = thumb.generate_thumbnails(str(video), "WINDAH KAGET?!", out_dir)
    assert [v["variant"] for v in variants] == ["v1", "v2", "v3"]
    assert variants[0]["with_text"] is False
    assert variants[1]["with_text"] is True and variants[2]["with_text"] is True
    for v in variants:
        p = out_dir / v["file"]
        assert p.exists()
        with Image.open(p) as im:
            assert im.size == (1080, 1920)
    manifest = thumb.read_manifest(out_dir)
    assert manifest is not None and manifest["selected"] == "v2"
    assert manifest["title"] == "WINDAH KAGET?!"


def test_trim_ditolak_bila_durasi_di_luar_aturan(tmp_path, monkeypatch):
    """Endpoint trim: 30s harus 20-48 detik, 10 detik ditolak 422.

    Job dibuat langsung lewat store (tanpa POST /jobs) supaya worker
    background tidak mengganti kandidat contoh di tengah tes —
    di CI, worker sempat jalan (jaringan CI tembus ke YouTube) dan
    kandidat "_1" hilang diganti hasil analisis, jadi trim 404.
    """
    from fastapi.testclient import TestClient

    from app import store
    from app.database import connect
    from app.main import app

    db = tmp_path / "t.db"
    monkeypatch.setenv("AUTOCLIPPER_DB", str(db))
    conn = connect(db)
    job = store.create_job(
        conn, "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "30s", "auto", "id")
    job_id = job["job_id"]
    conn.close()
    with TestClient(app) as client:
        cid = job_id + "_1"  # kandidat contoh id job_1
        r2 = client.post(f"/api/v1/jobs/{job_id}/candidates/{cid}/trim",
                         json={"start_seconds": 0, "end_seconds": 10})
        assert r2.status_code == 422
        r3 = client.post(f"/api/v1/jobs/{job_id}/candidates/{cid}/trim",
                         json={"start_seconds": 100, "end_seconds": 130})
        assert r3.status_code == 200
        assert r3.json()["start_seconds"] == 100
