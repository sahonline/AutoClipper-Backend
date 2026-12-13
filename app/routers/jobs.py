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

from ..database import connect
from ..worker import render_selected, run_job
from ..schemas import (
    CandidateOut,
    EditorSettings,
    JobCreate,
    JobOut,
    JobSelect,
)
from .. import store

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
    return store.update_job(conn, job_id, status="selected",
                            stage="selected", message="Klip terpilih disimpan") or job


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
                            progress=50, message="Render dimulai") or job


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
            "note": "Render sederhana Tahap 2b — tanpa ASS/face tracking"}


@router.post("/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: str, _auth: None = Depends(verify_token), conn=Depends(_conn)):
    job = store.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    return store.update_job(conn, job_id, status="cancelled", stage="cancelled",
                            message="Job dibatalkan") or job


@router.post("/{job_id}/publish")
def publish_job(job_id: str, _auth: None = Depends(verify_token), conn=Depends(_conn)):
    # STUB Tahap 2a: publish sungguhan di Tahap 6.
    if store.get_job(conn, job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan")
    raise HTTPException(status_code=501, detail="Publish belum aktif — Tahap 6")
