"""Endpoint /api/v1/jobs — Tahap 2b.

Pipeline nyata (adapter): metadata yt-dlp → caption YouTube →
analisis fallback deterministik → kandidat di DB → render FFmpeg
sederhana. Belum 5 agent LLM (Tahap 3), belum Whisper (butuh torch),
belum render lengkap Cheat Clip PRO (ASS/face tracking).
"""
from __future__ import annotations

import os
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from fastapi.responses import FileResponse

from ..database import connect
from ..pipeline import CLIP_RANGES
from ..worker import render_selected, run_job
from ..schemas import (
    CandidateOut,
    EditorSettings,
    JobCreate,
    JobOut,
    JobSelect,
    PublishRequest,
    ThumbnailGenerateRequest,
    ThumbnailOut,
    ThumbnailSelectRequest,
    TrimRequest,
)
from .. import export as export_mod
from .. import store, thumbnail as thumbnail_mod

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


def verify_token(x_api_key: Annotated[str | None, Header()] = None) -> None:
    """Bila env AUTOCLIPPER_API_TOKEN diisi, wajib header X-API-Key yang cocok.
    Bila kosong, akses terbuka — mode lokal saja, seperti Cheat Clip PRO."""
    expected = os.environ.get("AUTOCLIPPER_API_TOKEN")
    if expected and x_api_key != expected:
        raise HTTPException(status_code=401, detail="API key tidak cocok")


def _conn():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


@router.post("", response_model=JobOut, status_code=201)
def create_job(payload: JobCreate, background: BackgroundTasks,
               _auth: None = Depends(verify_token), conn=Depends(_conn)):
    if payload.duration_pref not in ("15s", "30s", "60s", "auto"):
        raise HTTPException(status_code=422, detail="duration_pref harus 15s/30s/60s/auto")
    job = store.create_job(
        conn, payload.source_url, payload.duration_pref,
        str(payload.target_clip_count), payload.transcript_language,
    )
    # Tahap 2b: worker jalan di background — metadata → caption → analisis.
    background.add_task(run_job, job["job_id"])
    return job


@router.get("", response_model=list[JobOut])
def list_jobs(status: str | None = None, _auth: None = Depends(verify_token),
              conn=Depends(_conn)):
    return store.list_jobs(conn, status)


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: str, _auth: None = Depends(verify_token), conn=Depends(_conn)):
    job = store.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    return job


@router.get("/{job_id}/candidates", response_model=list[CandidateOut])
def get_candidates(job_id: str, _auth: None = Depends(verify_token), conn=Depends(_conn)):
    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    return store.list_candidates(conn, job_id)


@router.post("/{job_id}/select", response_model=JobOut)
def select_clips(job_id: str, payload: JobSelect,
                 _auth: None = Depends(verify_token), conn=Depends(_conn)):
    job = store.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    store.select_candidates(conn, job_id, payload.selected_clip_ids)
    if payload.editor_settings is not None:
        store.save_editor_settings(conn, job_id, payload.editor_settings)
    # Bersihkan error lama supaya tidak tampil saat job dipilih ulang.
    return store.update_job(conn, job_id, status="selected",
                            stage="selected", message="Klip terpilih disimpan",
                            error=None) or job


@router.post("/{job_id}/candidates/{candidate_id}/trim", response_model=CandidateOut)
def trim_candidate(job_id: str, candidate_id: str, payload: TrimRequest,
                   _auth: None = Depends(verify_token), conn=Depends(_conn)):
    """Tahap 4 — geser start/end kandidat (Step 2 Ruang). Validasi
    aturan durasi spek §2.5; di luar itu 422."""
    job = store.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    min_s, max_s, _ = CLIP_RANGES.get(job["duration_pref"], CLIP_RANGES["30s"])
    dur = payload.end_seconds - payload.start_seconds
    if payload.start_seconds < 0 or dur < min_s or dur > max_s:
        raise HTTPException(
            status_code=422,
            detail=f"Durasi klip harus {min_s}-{max_s} detik untuk {job['duration_pref']}",
        )
    updated = store.update_candidate_range(
        conn, job_id, candidate_id, payload.start_seconds, payload.end_seconds)
    if updated is None:
        raise HTTPException(status_code=404, detail="Kandidat tidak ditemukan")
    return updated


def _thumb_dir(job_id: str):
    from pathlib import Path
    return Path(__file__).resolve().parent.parent.parent / "data" / "thumbnails" / job_id


@router.post("/{job_id}/thumbnails", response_model=list[ThumbnailOut])
def generate_thumbnails(job_id: str, payload: ThumbnailGenerateRequest,
                        _auth: None = Depends(verify_token), conn=Depends(_conn)):
    """Tahap 4 — buat 3 varian thumbnail dari MP4 HASIL RENDER
    (bukan dari sumber YouTube)."""
    from pathlib import Path

    job = store.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    render = (Path(__file__).resolve().parent.parent.parent / "data" / "renders"
              / job_id / f"{payload.clip_id}.mp4")
    if not render.exists():
        raise HTTPException(status_code=404,
                            detail="File render belum ada — render klip dulu")
    title = payload.title or job["video_title"] or "MOMEN VIRAL"
    try:
        variants = thumbnail_mod.generate_thumbnails(str(render), title, _thumb_dir(job_id))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal buat thumbnail: {exc}") from exc
    return [ThumbnailOut(**v, url=f"/api/v1/jobs/{job_id}/thumbnails/{v['variant']}") for v in variants]


@router.get("/{job_id}/thumbnails", response_model=list[ThumbnailOut])
def list_thumbnails(job_id: str, _auth: None = Depends(verify_token), conn=Depends(_conn)):
    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    manifest = thumbnail_mod.read_manifest(_thumb_dir(job_id))
    if not manifest:
        return []
    return [ThumbnailOut(**v, url=f"/api/v1/jobs/{job_id}/thumbnails/{v['variant']}")
            for v in manifest["variants"]]


@router.get("/{job_id}/thumbnails/{variant}")
def get_thumbnail_file(job_id: str, variant: str,
                       _auth: None = Depends(verify_token), conn=Depends(_conn)):
    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    path = _thumb_dir(job_id) / f"thumb-{variant}.png"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Varian thumbnail tidak ditemukan")
    return FileResponse(path, media_type="image/png")


@router.post("/{job_id}/thumbnails/select")
def select_thumbnail(job_id: str, payload: ThumbnailSelectRequest,
                     _auth: None = Depends(verify_token), conn=Depends(_conn)):
    import json

    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    manifest = thumbnail_mod.read_manifest(_thumb_dir(job_id))
    if not manifest or payload.variant not in {v["variant"] for v in manifest["variants"]}:
        raise HTTPException(status_code=404, detail="Varian thumbnail tidak ditemukan")
    manifest["selected"] = payload.variant
    (_thumb_dir(job_id) / "thumbnails.json").write_text(json.dumps(manifest, indent=2))
    return {"job_id": job_id, "selected": payload.variant}


@router.get("/{job_id}/editor-settings", response_model=EditorSettings)
def get_editor_settings(job_id: str, _auth: None = Depends(verify_token),
                        conn=Depends(_conn)):
    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    return store.get_editor_settings(conn, job_id)


@router.put("/{job_id}/editor-settings", response_model=EditorSettings)
def put_editor_settings(job_id: str, payload: EditorSettings,
                        _auth: None = Depends(verify_token), conn=Depends(_conn)):
    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    store.save_editor_settings(conn, job_id, payload)
    return payload


@router.post("/{job_id}/render", response_model=JobOut)
def start_render(job_id: str, background: BackgroundTasks,
                 _auth: None = Depends(verify_token), conn=Depends(_conn)):
    job = store.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    # Tahap 2b: render FFmpeg sederhana di background.
    background.add_task(render_selected, job_id)
    return store.update_job(conn, job_id, status="rendering", stage="render",
                            progress=50, message="Render dimulai", error=None) or job


@router.get("/{job_id}/results")
def get_results(job_id: str, _auth: None = Depends(verify_token), conn=Depends(_conn)):
    from pathlib import Path

    job = store.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    out_dir = Path(__file__).resolve().parent.parent.parent / "data" / "renders" / job_id
    clips = []
    if out_dir.exists():
        for f in sorted(out_dir.glob("*.mp4")):
            clips.append({"clip_id": f.stem, "file": f.name,
                          "download_url": f"/api/v1/jobs/{job_id}/results/{f.name}"})
    return {"job_id": job_id, "status": job["status"], "clips": clips, "zip_url": None,
            "note": "Render sederhana — tanpa ASS karaoke; layout split facecam bila terdeteksi"}


@router.get("/{job_id}/results/{filename}")
def download_result_file(job_id: str, filename: str,
                         _auth: None = Depends(verify_token), conn=Depends(_conn)):
    """Tahap 5 — unduh 1 MP4 hasil render."""
    from pathlib import Path

    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    if "/" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Nama file tidak valid")
    path = (Path(__file__).resolve().parent.parent.parent / "data" / "renders"
            / job_id / filename)
    if not path.exists():
        raise HTTPException(status_code=404, detail="File hasil tidak ditemukan")
    return FileResponse(path, media_type="video/mp4", filename=filename)


def _export_dir():
    from pathlib import Path
    return Path(__file__).resolve().parent.parent.parent / "data" / "exports"


@router.post("/{job_id}/export")
def create_export(job_id: str, _auth: None = Depends(verify_token), conn=Depends(_conn)):
    """Tahap 5 — buat ZIP hasil (MP4 + thumbnail terpilih + metadata).
    ZIP aman 24 jam."""
    from pathlib import Path

    job = store.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    base = Path(__file__).resolve().parent.parent.parent / "data"
    export_mod.cleanup_old_exports(_export_dir())
    settings = store.get_editor_settings(conn, job_id)
    candidates = store.list_candidates(conn, job_id)
    metadata = {
        "video_title": job["video_title"],
        "source_url": job["source_url"],
        "title": settings.hook_title or job["video_title"] or "",
        "subtitle_style": settings.subtitle_style,
        "streamer_layout": settings.streamer_layout,
        "clips": [
            {"id": c["id"], "title": c["title"], "start_seconds": c["start_seconds"],
             "end_seconds": c["end_seconds"], "score": c["score"], "selected": c["selected"]}
            for c in candidates
        ],
    }
    try:
        zip_path = export_mod.build_export_zip(
            job_id, base / "renders" / job_id, base / "thumbnails" / job_id,
            metadata, _export_dir())
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"job_id": job_id,
            "zip_url": f"/api/v1/jobs/{job_id}/export",
            "size_bytes": zip_path.stat().st_size,
            "expires_in_hours": export_mod.RETENTION_HOURS}


@router.get("/{job_id}/export")
def download_export(job_id: str, _auth: None = Depends(verify_token), conn=Depends(_conn)):
    """Tahap 5 — unduh ZIP hasil. 410 bila sudah kedaluwarsa (>24 jam)."""
    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    export_mod.cleanup_old_exports(_export_dir())
    zip_path = _export_dir() / f"{job_id}.zip"
    if not zip_path.exists():
        raise HTTPException(status_code=404,
                            detail="ZIP belum dibuat — panggil POST /export dulu")
    if export_mod.is_expired(zip_path):
        zip_path.unlink(missing_ok=True)
        raise HTTPException(status_code=410, detail="ZIP kedaluwarsa (>24 jam) — buat ulang")
    return FileResponse(zip_path, media_type="application/zip",
                        filename=f"autoclipper-{job_id}.zip")


@router.post("/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: str, _auth: None = Depends(verify_token), conn=Depends(_conn)):
    job = store.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    return store.update_job(conn, job_id, status="cancelled", stage="cancelled",
                            message="Job dibatalkan") or job


@router.post("/{job_id}/publish")
def publish_job(job_id: str, payload: PublishRequest,
                _auth: None = Depends(verify_token), conn=Depends(_conn)):
    """Tahap 6 (P1) — buat rencana publish per platform. Backend
    menyiapkan file + metadata + jadwal; upload-nya lewat jalur
    utama tiap platform (Studio/Page/aplikasi), bukan API otomatis."""
    from .. import publish as publish_mod

    job = store.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    try:
        platforms = publish_mod.validate_platforms(payload.platforms)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    settings = store.get_editor_settings(conn, job_id)
    plan = publish_mod.build_plan(
        job, settings.model_dump(), platforms, payload.schedule_at,
        payload.thumbnail_variant)
    store.create_publish_plan(conn, job_id, plan)
    return {"job_id": job_id, "plan": plan,
            "note": "Publish utama lewat jalur tiap platform; Buffer hanya cadangan",
            "buffer_available": publish_mod.buffer_available()}


@router.get("/{job_id}/publish")
def get_publish_status(job_id: str, _auth: None = Depends(verify_token),
                       conn=Depends(_conn)):
    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    return {"job_id": job_id, "platforms": store.list_publish(conn, job_id)}


@router.post("/{job_id}/publish/{platform}/confirm")
def confirm_publish(job_id: str, platform: str, payload: dict,
                    _auth: None = Depends(verify_token), conn=Depends(_conn)):
    """Tandai 1 platform sudah tayang, beserta URL hasilnya."""
    from .. import publish as publish_mod

    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    if platform not in publish_mod.PLATFORMS:
        raise HTTPException(status_code=422, detail=f"Platform tidak dikenal: {platform}")
    result_url = (payload or {}).get("result_url")
    updated = store.update_publish(conn, job_id, platform, "published", result_url)
    if updated is None:
        raise HTTPException(status_code=404, detail="Rencana publish belum dibuat")
    return {"job_id": job_id, **updated}


@router.post("/{job_id}/publish/{platform}/retry")
def retry_publish(job_id: str, platform: str,
                  _auth: None = Depends(verify_token), conn=Depends(_conn)):
    """Retry per platform: kembalikan status failed → ready."""
    from .. import publish as publish_mod

    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    if platform not in publish_mod.PLATFORMS:
        raise HTTPException(status_code=422, detail=f"Platform tidak dikenal: {platform}")
    updated = store.update_publish(conn, job_id, platform, "ready")
    if updated is None:
        raise HTTPException(status_code=404, detail="Rencana publish belum dibuat")
    return {"job_id": job_id, **updated}
