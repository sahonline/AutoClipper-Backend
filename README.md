# Auto Clipper Backend — Tahap 2a kerangka

Backend untuk APK Auto Clipper. Python + FastAPI + SQLite.
APK di HP cuma remote + monitor; backend di server/VM yang kerja.

## Status: Tahap 6 selesai, ter-push ke GitHub (28 tes lolos)

Tahap 6 backend: `app/publish.py` + tabel `publish_jobs` — rencana
publish per platform (youtube_shorts/tiktok/facebook) dengan status
ready/scheduled/published/failed, instruksi jalur utama tiap
platform (Studio/Page/aplikasi), konfirmasi hasil + retry per
platform. Buffer hanya cadangan: tanpa `BUFFER_ACCESS_TOKEN`
menjawab jujur belum terpasang. Upload otomatis penuh via API
(YT Data API OAuth, TikTok Posting API, FB Graph) TIDAK ada di
tahap ini — butuh kredensial + persetujuan akun di server.

## Status lama: Tahap 5 selesai, ter-push ke GitHub (24 tes lolos; ekspor live terbukti)

Tahap 5 backend: `app/export.py` — ZIP per job (MP4 + thumbnail
terpilih + metadata.json), retensi 24 jam + lazy cleanup.
Endpoint `POST /export`, `GET /export` (410 bila kedaluwarsa),
`GET /results/{filename}` (unduh 1 klip — sebelumnya URL-nya ada
tapi rutenya belum ada). Terbukti live: ZIP 123.924 byte berisi
clips + thumbnail-v2.png + metadata.json; unduh klip 200.

## Status lama: Tahap 4 selesai, ter-push ke GitHub (21 tes lolos)

Tahap 4 backend: `app/thumbnail.py` — 3 varian thumbnail 9:16 dari
MP4 HASIL RENDER (frame asli, hanya teks komik + garis kecepatan),
V1 tanpa teks, V2 frame terbaik + teks, V3 frame kedua + teks;
skor frame terang + detail (tanpa deteksi wajah di v1). Endpoint
`POST /thumbnails`, `GET /thumbnails`, `GET /thumbnails/{variant}`,
`POST /thumbnails/select`, dan `POST /candidates/{id}/trim` (geser
start/end, validasi durasi spek §2.5). Tes: video sintetis testsrc
→ 3 PNG 1080x1920 + manifest; trim 10 detik untuk 30s ditolak 422.

## Status lama: Tahap 3 lima agent Gemini selesai di workspace (18 tes lolos; live fallback tanpa API key terbukti)

Tahap 3: `app/agents.py` — SOP permanen per agent + surat tugas
otomatis per job dari Koordinator. Analis Momen (6 klip + score
virality LLM), Penulis Hook (judul/deskripsi/tag gaya FRUNSKY GG),
Editor (saran layout/subtitle), QC (cek kandidat), Koordinator
(orchestrator, bukan LLM). Model default `gemini-3.5-flash-lite`
(env `GEMINI_MODEL`), API key HANYA lewat env `GEMINI_API_KEY`.
Tanpa key / bila LLM gagal: fallback deterministik Tahap 2b dan
summary agent menulis jujur "(fallback, tanpa API key)".

Terbukti live (tanpa API key, Rick Astley 213 detik):
`candidates_ready`, 6 kandidat, Analis "6 klip ditemukan, score
tertinggi 88 (fallback, tanpa API key)". Jalur LLM asli BELUM
terbukti — butuh `GEMINI_API_KEY` di server saat deploy.

## Status lama: Tahap 2b adapter pipeline (terbukti analisis, render masih lambat di VM)

Termasuk:
- `POST /api/v1/jobs` — buat job, worker background jalan: metadata yt-dlp → caption YouTube → analisis fallback → kandidat nyata di DB
- `GET /api/v1/jobs` — daftar job (riwayat)
- `GET /api/v1/jobs/{job_id}` — status + progres + 5 kartu agent
- `GET /api/v1/jobs/{job_id}/candidates` — kandidat hasil analisis (`is_sample=false`)
- `POST /api/v1/jobs/{job_id}/select` — kirim centang + setting editor
- `GET/PUT /api/v1/jobs/{job_id}/editor-settings` — setting editor per job
- `POST /api/v1/jobs/{job_id}/render` — render FFmpeg sederhana 1080x1920 di background, file di `data/renders/<job_id>/`
- `GET /api/v1/jobs/{job_id}/results` — daftar file MP4 hasil
- `POST /api/v1/jobs/{job_id}/cancel` — batalkan job
- `GET /api/health` — cek backend hidup

Terbukti 13 Des 2026:
- 10 tes pytest lolos
- Tes live video YouTube (Rick Astley, 213 detik): job `candidates_ready`, 6 kandidat nyata dari transkrip, score 56-88
- Tes render 1 klip 30 detik: **belum selesai dalam 2 menit di VM ini** (download + encode libx264 lambat, file .tmp masih ditulis saat server dimatikan) — render jalan, tapi belum terbukti selesai di VM; di server/Windows Rizki nanti perlu dites ulang
- Video Shorts `k0-r8Ih3k24` tidak bisa diambil yt-dlp ("Video unavailable")

Tidak termasuk (Tahap 3 / 6):
- 5 agent Gemini / LLM (Tahap 3) — analisis sekarang fallback deterministik, bukan LLM
- Whisper (butuh torch, belum terpasang) — bila caption tidak ada, job gagal
- Render lengkap Cheat Clip PRO (ASS karaoke, face tracking, NVENC) — render di sini potong + kanvas 1080x1920 saja
- Upload/publish ke YouTube Shorts / TikTok / Facebook (Tahap 6)
- API key Gemini — tidak ada di repo ini, nanti di env server saja

Catatan VM: jaringan VM lewat proxy self-signed, jadi yt-dlp butuh
env `AUTOCLIPPER_YTDLP_NOCERT=1` untuk tes di sini. Default mati.

## Jalankan lokal

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 27890
```

Lalu buka http://127.0.0.1:27890/docs

Database: SQLite di `data/autoclipper.db` (dibuat otomatis).
Auth: bila env `AUTOCLIPPER_API_TOKEN` diisi, wajib header
`X-API-Key: <token>`; bila kosong, akses terbuka (mode lokal saja).

## Tes

```bash
pytest -q
```
