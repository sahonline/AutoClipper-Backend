"""Tes Tahap 5 — ZIP ekspor + retensi 24 jam."""
import json
import zipfile
from datetime import datetime, timedelta, timezone

from app import export as exp


def _fake_render(tmp_path, name="job_x_c1.mp4"):
    p = tmp_path / "renders" / "job_x" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"fake-mp4-bytes")
    return p


def test_build_zip_isi_mp4_thumbnail_metadata(tmp_path):
    _fake_render(tmp_path)
    thumbs = tmp_path / "thumbs" / "job_x"
    thumbs.mkdir(parents=True, exist_ok=True)
    (thumbs / "thumb-v2.png").write_bytes(b"fake-png")
    (thumbs / "thumbnails.json").write_text(json.dumps({"selected": "v2"}))
    z = exp.build_export_zip(
        "job_x", tmp_path / "renders" / "job_x", thumbs,
        {"title": "WINDAH KAGET?!"}, tmp_path / "exports")
    assert z.exists()
    with zipfile.ZipFile(z) as zf:
        names = zf.namelist()
        assert "clips/job_x_c1.mp4" in names
        assert "thumbnail-v2.png" in names
        meta = json.loads(zf.read("metadata.json"))
        assert meta["title"] == "WINDAH KAGET?!"
        assert meta["job_id"] == "job_x"
        assert "expires_at" in meta


def test_build_zip_gagal_bila_belum_ada_render(tmp_path):
    import pytest
    with pytest.raises(FileNotFoundError):
        exp.build_export_zip("job_x", tmp_path / "renders" / "job_x",
                             tmp_path / "thumbs", {}, tmp_path / "exports")


def test_is_expired_24_jam(tmp_path):
    z = tmp_path / "job_x.zip"
    z.write_bytes(b"x")
    assert exp.is_expired(z) is False
    # Simulasi file berumur 25 jam: ubah mtime.
    import os
    mtime = (datetime.now(timezone.utc) - timedelta(hours=25)).timestamp()
    os.utime(z, (mtime, mtime))
    assert exp.is_expired(z) is True
    removed = exp.cleanup_old_exports(tmp_path)
    assert removed == ["job_x.zip"]
    assert not z.exists()
