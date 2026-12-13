"""Lapisan simpan/ambil job di SQLite. Pure Python + sqlite3."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone

from .database import AGENT_NAMES, connect
from .schemas import EditorSettings

SAMPLE_CANDIDATES = [
    ("1", "WINDAH JUAL MOBIL EMAS?! LANGSUNG TAJIR?!", 125, 155, 92, "Ini mobil emas, langsung laku!"),
    ("2", "RITUAL SATANISME DI GTA?! WINDAH KAGET!", 340, 372, 88, "Eh, ini tempat apa sih?"),
    ("3", "BRANDO BALIK! GTA 6 KEMBALI KE VICE CITY?!", 610, 638, 85, "Vice City, kita pulang!"),
    ("4", "MOMEN PALING LUCU STREAM KEMARIN", 820, 848, 79, "Nggak nyangka bisa gitu"),
    ("5", "REACTION WINDAH LIHAT UPDATE BARU", 1040, 1072, 74, "Wah, ini sih gila"),
    ("6", "KALAH TIPIS, TAPI MOMENNYA EPIC", 1290, 1318, 68, "Dikit lagi padahal"),
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_job(row: sqlite3.Row, agents: list[dict]) -> dict:
    return {
        "job_id": row["job_id"],
        "source_url": row["source_url"],
        "video_id": row["video_id"],
        "video_title": row["video_title"],
        "duration_pref": row["duration_pref"],
        "status": row["status"],
        "stage": row["stage"],
        "progress": row["progress"],
        "message": row["message"],
        "error": row["error"],
        "agents": agents,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_job(conn: sqlite3.Connection, source_url: str, duration_pref: str,
               target_clip_count: str, transcript_language: str) -> dict:
    job_id = f"job_{uuid.uuid4().hex[:12]}"
    now = _now()
    conn.execute(
        "INSERT INTO jobs (job_id, source_url, duration_pref, target_clip_count,"
        " transcript_language, status, stage, progress, message, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, 'queued', 'queued', 0, 'Job dibuat, menunggu antrean', ?, ?)",
        (job_id, source_url, duration_pref, str(target_clip_count), transcript_language, now, now),
    )
    for name, role in AGENT_NAMES:
        conn.execute(
            "INSERT INTO agent_runs (job_id, name, role, status, summary, updated_at)"
            " VALUES (?, ?, ?, 'waiting', '', ?)",
            (job_id, name, role, now),
        )
    # Kandidat CONTOH Tahap 2a — diganti hasil Analis nyata di Tahap 2b/3.
    for cid, title, start, end, score, quote in SAMPLE_CANDIDATES:
        conn.execute(
            "INSERT INTO candidates (id, job_id, title, start_seconds, end_seconds,"
            " score, quote, selected, is_sample) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1)",
            (f"{job_id}_{cid}", job_id, title, start, end, score, quote),
        )
    conn.commit()
    return get_job(conn, job_id)  # type: ignore[return-value]


def get_job(conn: sqlite3.Connection, job_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
    if row is None:
        return None
    agents = [
        {"name": r["name"], "role": r["role"], "status": r["status"], "summary": r["summary"]}
        for r in conn.execute(
            "SELECT * FROM agent_runs WHERE job_id = ? ORDER BY id", (job_id,)
        )
    ]
    return _row_to_job(row, agents)


def list_jobs(conn: sqlite3.Connection, status: str | None = None) -> list[dict]:
    if status:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status = ? ORDER BY created_at DESC", (status,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC").fetchall()
    out = []
    for row in rows:
        job = get_job(conn, row["job_id"])
        if job:
            out.append(job)
    return out


def update_job(conn: sqlite3.Connection, job_id: str, **fields) -> dict | None:
    allowed = {"status", "stage", "progress", "message", "error", "video_id", "video_title"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if sets:
        sets["updated_at"] = _now()
        clause = ", ".join(f"{k} = ?" for k in sets)
        conn.execute(f"UPDATE jobs SET {clause} WHERE job_id = ?", (*sets.values(), job_id))
        conn.commit()
    return get_job(conn, job_id)


def list_candidates(conn: sqlite3.Connection, job_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM candidates WHERE job_id = ? ORDER BY score DESC", (job_id,)
    ).fetchall()
    return [
        {
            "id": r["id"],
            "title": r["title"],
            "start_seconds": r["start_seconds"],
            "end_seconds": r["end_seconds"],
            "score": r["score"],
            "quote": r["quote"],
            "selected": bool(r["selected"]),
            "is_sample": bool(r["is_sample"]),
        }
        for r in rows
    ]


def update_candidate_range(conn: sqlite3.Connection, job_id: str, candidate_id: str,
                           start_seconds: int, end_seconds: int) -> dict | None:
    """Tahap 4 — geser start/end kandidat (Step 2 Ruang). Kembalikan
    kandidat baru, atau None bila id tidak ditemukan."""
    conn.execute(
        "UPDATE candidates SET start_seconds = ?, end_seconds = ?"
        " WHERE job_id = ? AND id = ?",
        (start_seconds, end_seconds, job_id, candidate_id),
    )
    conn.commit()
    rows = conn.execute(
        "SELECT * FROM candidates WHERE job_id = ? AND id = ?", (job_id, candidate_id)
    ).fetchall()
    if not rows:
        return None
    r = rows[0]
    return {
        "id": r["id"], "title": r["title"], "start_seconds": r["start_seconds"],
        "end_seconds": r["end_seconds"], "score": r["score"], "quote": r["quote"],
        "selected": bool(r["selected"]), "is_sample": bool(r["is_sample"]),
    }


def select_candidates(conn: sqlite3.Connection, job_id: str, selected_ids: list[str]) -> None:
    conn.execute("UPDATE candidates SET selected = 0 WHERE job_id = ?", (job_id,))
    for cid in selected_ids:
        conn.execute(
            "UPDATE candidates SET selected = 1 WHERE job_id = ? AND id = ?", (job_id, cid)
        )
    conn.commit()


def create_publish_plan(conn: sqlite3.Connection, job_id: str, plan: list[dict]) -> None:
    """Tahap 6 — simpan 1 baris publish_jobs per platform."""
    for item in plan:
        conn.execute(
            "INSERT INTO publish_jobs (job_id, platform, status, schedule_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(job_id, platform) DO UPDATE SET status = excluded.status,"
            " schedule_at = excluded.schedule_at, updated_at = excluded.updated_at",
            (job_id, item["platform"], item["status"], item.get("schedule_at"), _now()),
        )
    conn.commit()


def list_publish(conn: sqlite3.Connection, job_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM publish_jobs WHERE job_id = ? ORDER BY id", (job_id,)
    ).fetchall()
    return [
        {"platform": r["platform"], "status": r["status"],
         "schedule_at": r["schedule_at"], "result_url": r["result_url"],
         "error": r["error"]}
        for r in rows
    ]


def update_publish(conn: sqlite3.Connection, job_id: str, platform: str,
                   status: str, result_url: str | None = None,
                   error: str | None = None) -> dict | None:
    conn.execute(
        "UPDATE publish_jobs SET status = ?, result_url = ?, error = ?,"
        " updated_at = ? WHERE job_id = ? AND platform = ?",
        (status, result_url, error, _now(), job_id, platform),
    )
    conn.commit()
    rows = list_publish(conn, job_id)
    return next((r for r in rows if r["platform"] == platform), None)


def get_editor_settings(conn: sqlite3.Connection, job_id: str) -> EditorSettings:
    row = conn.execute(
        "SELECT settings_json FROM editor_settings WHERE job_id = ?", (job_id,)
    ).fetchone()
    if row is None:
        return EditorSettings()
    return EditorSettings(**json.loads(row["settings_json"]))


def save_editor_settings(conn: sqlite3.Connection, job_id: str, settings: EditorSettings) -> None:
    conn.execute(
        "INSERT INTO editor_settings (job_id, settings_json, updated_at) VALUES (?, ?, ?)"
        " ON CONFLICT(job_id) DO UPDATE SET settings_json = excluded.settings_json,"
        " updated_at = excluded.updated_at",
        (job_id, settings.model_dump_json(), _now()),
    )
    conn.commit()
