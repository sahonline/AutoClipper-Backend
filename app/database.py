"""SQLite untuk Auto Clipper Backend.

Sengaja pakai sqlite3 bawaan Python, tanpa ORM, supaya kerangka
Tahap 2a kecil dan gampang dibaca. Tabel mengikuti spek §5.4.
Job & agent_runs adalah data DB — TIDAK ikut cleanup file render.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    source_url TEXT NOT NULL,
    video_id TEXT,
    video_title TEXT,
    duration_pref TEXT NOT NULL DEFAULT '30s',
    target_clip_count TEXT NOT NULL DEFAULT 'auto',
    transcript_language TEXT NOT NULL DEFAULT 'id',
    status TEXT NOT NULL DEFAULT 'queued',
    stage TEXT NOT NULL DEFAULT 'queued',
    progress INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(job_id),
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'waiting',
    summary TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS candidates (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(job_id),
    title TEXT NOT NULL,
    start_seconds INTEGER NOT NULL,
    end_seconds INTEGER NOT NULL,
    score INTEGER NOT NULL,
    quote TEXT NOT NULL DEFAULT '',
    selected INTEGER NOT NULL DEFAULT 0,
    is_sample INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS editor_settings (
    job_id TEXT PRIMARY KEY REFERENCES jobs(job_id),
    settings_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS publish_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(job_id),
    platform TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ready',
    schedule_at TEXT,
    result_url TEXT,
    error TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(job_id, platform)
);
"""

AGENT_NAMES = [
    ("Koordinator", "Terima job, bagi tugas"),
    ("Analis Momen", "Cari 6 klip + score"),
    ("Penulis Hook", "Judul, deskripsi, tag"),
    ("Editor", "Render + thumbnail"),
    ("QC / Uploader", "Cek hasil, upload"),
]


def db_path() -> Path:
    env = os.environ.get("AUTOCLIPPER_DB")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "data" / "autoclipper.db"


def connect(path: Path | None = None) -> sqlite3.Connection:
    p = path or db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn
