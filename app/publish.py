"""Tahap 6 — publish (P1, keputusan Rizki 13 Des 2026).

Backend menyiapkan file + metadata + jadwal; publish UTAMA lewat
jalur terbukti YouTube Studio / Facebook / TikTok (bukan upload
otomatis penuh via API yang butuh OAuth baru). Buffer hanya CADANGAN
bila alur utama gagal/tidak tersedia untuk satu platform.

Yang backend lakukan di tahap ini:
- Rencana publish per job: 1 baris per platform (youtube_shorts,
  tiktok, facebook) dengan status ready/scheduled/published/failed
  + instruksi jalur tiap platform + link Studio/upload.
- Konfirmasi hasil per platform (URL video yang tayang) dan retry
  per platform bila gagal.
- Buffer: dicatat sebagai cadangan; bila env BUFFER_ACCESS_TOKEN
  belum dipasang, endpoint /publish/buffer menjawab jujur
  "belum terpasang" — bukan pura-pura terkirim.

Upload otomatis penuh (YouTube Data API OAuth, TikTok Content
Posting API, Facebook Graph video upload) TIDAK ada di tahap ini:
butuh kredensial + persetujuan akun di server, di luar kode.
"""
from __future__ import annotations

import os

PLATFORMS = ("youtube_shorts", "tiktok", "facebook")

# Jalur publish utama per platform (terbukti di Ruang Thumbnail Shorts).
PLATFORM_ROUTES = {
    "youtube_shorts": {
        "route": "studio",
        "label": "YouTube Studio",
        "url": "https://studio.youtube.com",
        "instruction": "Buka YouTube Studio → Buat → Upload video → pilih MP4 dari ZIP hasil, pasang thumbnail terpilih.",
    },
    "tiktok": {
        "route": "app",
        "label": "TikTok",
        "url": "https://www.tiktok.com/upload",
        "instruction": "Buka TikTok upload → pilih MP4 dari ZIP hasil, tempel judul + tag.",
    },
    "facebook": {
        "route": "page",
        "label": "Facebook Page Frunsky GG",
        "url": "https://www.facebook.com",
        "instruction": "Buka Halaman Frunsky GG → Buat Reel → pilih MP4 dari ZIP hasil, pasang thumbnail.",
    },
}

STATUSES = ("ready", "scheduled", "published", "failed")


def validate_platforms(platforms: list[str]) -> list[str]:
    """Buang duplikat, tolak platform yang tidak dikenal."""
    out = []
    for p in platforms:
        if p not in PLATFORMS:
            raise ValueError(f"Platform tidak dikenal: {p}")
        if p not in out:
            out.append(p)
    if not out:
        raise ValueError("Pilih minimal 1 platform")
    return out


def build_plan(job: dict, settings: dict, platforms: list[str],
               schedule_at: str | None, thumbnail_variant: int | None) -> list[dict]:
    """Rencana publish: 1 item per platform, lengkap dengan file
    hasil, metadata final, dan instruksi jalur."""
    plan = []
    for p in validate_platforms(platforms):
        route = PLATFORM_ROUTES[p]
        plan.append({
            "platform": p,
            "label": route["label"],
            "route": route["route"],
            "url": route["url"],
            "instruction": route["instruction"],
            "status": "scheduled" if schedule_at else "ready",
            "schedule_at": schedule_at,
            "title": settings.get("hook_title") or job.get("video_title") or "",
            "thumbnail_variant": thumbnail_variant,
        })
    return plan


def buffer_available() -> bool:
    """Buffer cadangan terpasang bila token-nya ada di env server."""
    return bool(os.environ.get("BUFFER_ACCESS_TOKEN", "").strip())
