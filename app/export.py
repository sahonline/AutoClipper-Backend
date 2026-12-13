"""Tahap 5 — hasil & unduh: paket ZIP per job.

Isi ZIP: MP4 hasil render + thumbnail terpilih + metadata.json
(judul final, deskripsi, tag, daftar klip + score).
Retensi: ZIP aman 24 jam (keputusan default Rizki 13 Des 2026).
Setelah 24 jam, ZIP dihapus saat ada permintaan export/unduh
berikutnya (lazy cleanup) — bukan cron terpisah di v1.
"""
from __future__ import annotations

import json
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

RETENTION_HOURS = 24


def build_export_zip(job_id: str, renders_dir: str | Path, thumbs_dir: str | Path,
                     metadata: dict, out_dir: str | Path) -> Path:
    """Bangun ZIP ekspor. Raise FileNotFoundError bila belum ada
    satu pun MP4 hasil render."""
    renders_dir = Path(renders_dir)
    thumbs_dir = Path(thumbs_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    mp4s = sorted(renders_dir.glob("*.mp4"))
    if not mp4s:
        raise FileNotFoundError("Belum ada MP4 hasil render untuk job ini")
    zip_path = out_dir / f"{job_id}.zip"
    manifest = dict(metadata)
    manifest["job_id"] = job_id
    manifest["exported_at"] = datetime.now(timezone.utc).isoformat()
    manifest["expires_at"] = (
        datetime.now(timezone.utc) + timedelta(hours=RETENTION_HOURS)
    ).isoformat()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for mp4 in mp4s:
            zf.write(mp4, arcname=f"clips/{mp4.name}")
        # Thumbnail terpilih (bila ada) — dari manifest thumbnails.json.
        thumb_manifest = thumbs_dir / "thumbnails.json"
        selected = None
        if thumb_manifest.exists():
            try:
                selected = json.loads(thumb_manifest.read_text()).get("selected", "v2")
            except (json.JSONDecodeError, KeyError):
                selected = "v2"
        if selected:
            thumb = thumbs_dir / f"thumb-{selected}.png"
            if thumb.exists():
                zf.write(thumb, arcname=f"thumbnail-{selected}.png")
        zf.writestr("metadata.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    return zip_path


def is_expired(zip_path: str | Path, now: datetime | None = None) -> bool:
    """True bila ZIP lebih tua dari retensi 24 jam."""
    now = now or datetime.now(timezone.utc)
    mtime = datetime.fromtimestamp(Path(zip_path).stat().st_mtime, tz=timezone.utc)
    return now - mtime > timedelta(hours=RETENTION_HOURS)


def cleanup_old_exports(out_dir: str | Path, now: datetime | None = None) -> list[str]:
    """Hapus ZIP yang kedaluwarsa di out_dir. Kembalikan nama file
    yang dihapus."""
    out_dir = Path(out_dir)
    removed = []
    if not out_dir.exists():
        return removed
    for zf in out_dir.glob("*.zip"):
        if is_expired(zf, now):
            zf.unlink()
            removed.append(zf.name)
    return removed
