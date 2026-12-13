"""Worker job Tahap 2b — jalan di background thread FastAPI.

Alur: metadata (0-10) → transkrip caption (10-30) → analisis
fallback (30-50) → kandidat siap. Render dipicu terpisah
lewat POST /render setelah user centang klip.
"""
from __future__ import annotations

import sqlite3
import uuid

from . import agents, pipeline, store
from .database import connect


def _set_agent(conn: sqlite3.Connection, job_id: str, name: str, status: str, summary: str = ""):
    conn.execute(
        "UPDATE agent_runs SET status = ?, summary = ?, updated_at = datetime('now')"
        " WHERE job_id = ? AND name = ?",
        (status, summary, job_id, name),
    )
    conn.commit()


def run_job(job_id: str, db_path=None):
    conn = connect(db_path) if db_path else connect()
    try:
        job = store.get_job(conn, job_id)
        if job is None:
            return
        url = job["source_url"]
        duration_pref = job["duration_pref"]

        store.update_job(conn, job_id, status="analyzing", stage="metadata",
                         progress=5, message="Mengambil metadata video")
        _set_agent(conn, job_id, "Koordinator", "running", f"Job {job_id} diterima")
        try:
            meta = pipeline.fetch_metadata(url)
        except Exception as exc:  # noqa: BLE001 — laporkan ke job, jangan crash worker
            store.update_job(conn, job_id, status="failed", stage="metadata",
                             progress=5, message="Gagal ambil metadata", error=str(exc)[:500])
            _set_agent(conn, job_id, "Koordinator", "failed", str(exc)[:200])
            return
        store.update_job(conn, job_id, status="analyzing", stage="metadata",
                         progress=10, message=f"Video: {meta.title}",
                         video_id=meta.video_id, video_title=meta.title)
        _set_agent(conn, job_id, "Koordinator", "done", f"Video: {meta.title}")

        store.update_job(conn, job_id, stage="transcript", progress=20,
                         message="Mengambil caption YouTube")
        lines = pipeline.fetch_transcript(meta.video_id) if meta.video_id else []
        if not lines:
            store.update_job(conn, job_id, status="failed", stage="transcript",
                             progress=20, message="Caption tidak ditemukan",
                             error="Tidak ada caption id/en; Whisper belum terpasang di backend ini")
            return
        store.update_job(conn, job_id, stage="transcript", progress=30,
                         message=f"Transkrip: {len(lines)} baris")

        # Tahap 3 — 5 agent Gemini. Koordinator sudah selesai di atas.
        # Bila API key tidak ada / LLM gagal, jatuh ke fallback Tahap 2b
        # dan dicatat jujur di summary agent (bukan pura-pura hasil LLM).
        store.update_job(conn, job_id, stage="analysis", progress=40,
                         message="Menganalisis momen (5 agent Gemini)")
        _set_agent(conn, job_id, "Analis Momen", "running", "Mencari momen dari transkrip")
        llm_mode = False
        candidates = []
        if agents.agents_available():
            try:
                candidates = agents.analis_momen(lines, duration_pref)
                llm_mode = True
            except Exception as exc:  # noqa: BLE001 — fallback, jangan gagalkan job
                _set_agent(conn, job_id, "Analis Momen", "running",
                           f"LLM gagal ({str(exc)[:100]}), pakai fallback")
        if not candidates:
            candidates = pipeline.synthesize_candidates(lines, duration_pref, target_count=6)
        if not candidates:
            store.update_job(conn, job_id, status="failed", stage="analysis",
                             progress=40, message="Tidak ada kandidat dari transkrip",
                             error="Transkrip terlalu pendek / kosong")
            _set_agent(conn, job_id, "Analis Momen", "failed", "Tidak ada kandidat")
            return
        _set_agent(conn, job_id, "Analis Momen", "done",
                   f"{len(candidates)} klip ditemukan, score tertinggi "
                   f"{max(c['score'] for c in candidates)}"
                   + (" (Gemini)" if llm_mode else " (fallback, tanpa API key)"))

        # Penulis Hook (LLM) — ganti judul kandidat dengan hook final.
        _set_agent(conn, job_id, "Penulis Hook", "running", "Menulis judul hook")
        if llm_mode:
            try:
                hooks = agents.penulis_hook(
                    [{"id": f"c{i+1}", **c} for i, c in enumerate(candidates)],
                    meta.title,
                )
                by_id = {h["candidate_id"]: h for h in hooks}
                for i, cand in enumerate(candidates):
                    h = by_id.get(f"c{i+1}") or by_id.get(str(i + 1))
                    if h and h["hook_title"]:
                        cand["title"] = h["hook_title"]
                _set_agent(conn, job_id, "Penulis Hook", "done",
                           f"{len(hooks)} hook ditulis (Gemini)")
            except Exception as exc:  # noqa: BLE001 — judul fallback tetap dipakai
                _set_agent(conn, job_id, "Penulis Hook", "done",
                           f"LLM gagal ({str(exc)[:100]}), judul fallback dipakai")
        else:
            _set_agent(conn, job_id, "Penulis Hook", "done",
                       "Judul fallback (tanpa API key)")

        # QC (LLM) — cek kandidat sebelum ditampilkan ke user.
        _set_agent(conn, job_id, "QC / Uploader", "running", "Mengecek kandidat")
        if llm_mode:
            try:
                qc = agents.qc_check(candidates)
                issues = "; ".join(qc["issues"][:3]) or "tidak ada masalah"
                _set_agent(conn, job_id, "QC / Uploader", "done",
                           f"QC: {'lolos' if qc['ok'] else 'ada catatan'} — {issues}")
            except Exception as exc:  # noqa: BLE001
                _set_agent(conn, job_id, "QC / Uploader", "done",
                           f"QC dilewati (LLM gagal: {str(exc)[:100]})")
        else:
            _set_agent(conn, job_id, "QC / Uploader", "done",
                       "QC dilewati (tanpa API key)")

        # Ganti kandidat contoh dengan kandidat hasil analisis (is_sample=0).
        conn.execute("DELETE FROM candidates WHERE job_id = ?", (job_id,))
        for i, cand in enumerate(candidates):
            conn.execute(
                "INSERT INTO candidates (id, job_id, title, start_seconds, end_seconds,"
                " score, quote, selected, is_sample) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0)",
                (f"{job_id}_c{i+1}", job_id, cand["title"], cand["start_seconds"],
                 cand["end_seconds"], cand["score"], cand["quote"]),
            )
        conn.commit()
        # (Summary Analis sudah ditulis di blok Tahap 3 di atas, lengkap
        # dengan "(Gemini)" / "(fallback, tanpa API key)" — jangan timpa.)
        store.update_job(conn, job_id, status="candidates_ready", stage="candidates",
                         progress=50,
                         message=f"{len(candidates)} kandidat siap — silakan centang di APK")
    finally:
        conn.close()


def render_selected(job_id: str, db_path=None):
    """Render klip tercentang dengan FFmpeg sederhana (pipeline.render_clip_simple)."""
    from pathlib import Path

    conn = connect(db_path) if db_path else connect()
    try:
        job = store.get_job(conn, job_id)
        if job is None:
            return
        selected = [c for c in store.list_candidates(conn, job_id) if c["selected"]]
        if not selected:
            store.update_job(conn, job_id, status="failed", stage="render",
                             message="Tidak ada klip tercentang", error="Pilih minimal 1 klip")
            return
        out_dir = Path(__file__).resolve().parent.parent / "data" / "renders" / job_id
        out_dir.mkdir(parents=True, exist_ok=True)
        _set_agent(conn, job_id, "Editor", "running", f"Render {len(selected)} klip")
        # Editor (LLM) — saran layout/subtitle. Render sederhana Tahap 2b
        # belum memakai saran ini (tanpa ASS/face tracking), jadi saran
        # hanya dicatat di summary; render tetap jalan bila LLM gagal.
        if agents.agents_available():
            try:
                saran = agents.editor_saran(selected, {})
                _set_agent(conn, job_id, "Editor", "running",
                           f"Saran: {saran['layout']} / {saran['subtitle_style']} — {saran['notes']}")
            except Exception as exc:  # noqa: BLE001
                _set_agent(conn, job_id, "Editor", "running",
                           f"Saran dilewati (LLM gagal: {str(exc)[:100]})")
        # Perbaikan kecil: bersihkan error lama saat render dimulai,
        # supaya pesan error percobaan sebelumnya tidak tetap tampil
        # padahal job sedang rendering / sudah done.
        store.update_job(conn, job_id, status="rendering", stage="render",
                         progress=60, message="Render dimulai", error=None)
        layouts: list[str] = []
        for i, clip in enumerate(selected):
            out = str(out_dir / f"{clip['id']}.mp4")
            try:
                result = pipeline.render_clip_simple(job["source_url"], clip["start_seconds"],
                                                     clip["end_seconds"], out)
                layouts.append(result["layout"])
            except Exception as exc:  # noqa: BLE001
                store.update_job(conn, job_id, status="failed", stage="render",
                                 message="Render gagal", error=str(exc)[:500])
                _set_agent(conn, job_id, "Editor", "failed", str(exc)[:200])
                return
            progress = 60 + int((i + 1) / len(selected) * 20)
            store.update_job(conn, job_id, progress=progress,
                             message=f"Render klip {i+1} dari {len(selected)} selesai")
        layout_note = ", ".join(sorted(set(layouts))) or "full_frame"
        facecam_note = ("facecam terdeteksi — split atas/bawah"
                        if "split_top_cam" in layouts else
                        "facecam tidak ditemukan — full-frame")
        _set_agent(conn, job_id, "Editor", "done",
                   f"{len(selected)} klip ter-render ({layout_note}; {facecam_note})")
        store.update_job(conn, job_id, status="done", stage="done", progress=100,
                         message="Selesai — hasil bisa diunduh")
    finally:
        conn.close()
