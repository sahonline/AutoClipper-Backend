"""Auto Clipper Backend — Tahap 2a kerangka.

Jalankan: uvicorn app.main:app --host 127.0.0.1 --port 27890
Docs: http://127.0.0.1:27890/docs
"""
from __future__ import annotations

from fastapi import FastAPI

from .routers import jobs

app = FastAPI(title="Auto Clipper Backend", version="0.1.0")
app.include_router(jobs.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "auto-clipper-backend", "stage": "2a-skeleton"}
