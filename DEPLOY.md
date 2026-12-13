# Deploy Backend Auto Clipper — Tahap 7

Backend: FastAPI + SQLite, Python 3.11+, FFmpeg, yt-dlp.
Jalan di server/VM (bukan di HP). APK di HP hanya memanggil API-nya.

## 1. Persiapan server

- Python 3.11 atau 3.12, `ffmpeg` + `ffprobe` terpasang.
- Port yang dipakai: **27890** (boleh diganti, sesuaikan alamat di APK).
- Server harus bisa dijangkau HP: IP publik / domain + HTTPS, atau
  IP LAN yang sama bila HP dan server satu WiFi.

## 2. Ambil kode

```bash
git clone https://github.com/sahonline/AutoClipper-Backend.git
cd AutoClipper-Backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## 3. Environment (WAJIB di server, jangan masuk repo/chat)

Buat file `.env` atau export di service:

```bash
GEMINI_API_KEY=isi-di-server-saja        # wajib untuk 5 agent LLM
GEMINI_MODEL=gemini-3.5-flash-lite       # opsional, ini default
AUTOCLIPPER_API_TOKEN=isi-bila-mau-kunci-api  # opsional, kosong = terbuka lokal
AUTOCLIPPER_DB=/var/lib/autoclipper/autoclipper.db  # opsional
```

Tanpa `GEMINI_API_KEY`, backend tetap jalan dengan fallback
deterministik — kartu agent akan menulis jujur "(fallback, tanpa
API key)", bukan pura-pura hasil LLM.

## 4. Jalankan (tes dulu)

```bash
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 27890
curl http://127.0.0.1:27890/api/health
# {"status":"ok","service":"auto-clipper-backend",...}
```

### 4a. Jalankan di VM Muse (khusus uji live / Tahap 7)

Di VM, key Gemini TIDAK dimasukkan manual — pakai launcher yang
mengambil surrogate fresh dari secure vault (konektor `custom.gemini`)
tiap kali start:

```bash
bash scripts/run-backend.sh
# backend jalan di http://127.0.0.1:27890, GEMINI_API_KEY=<surrogate>
```

Surrogate (`hsurr:...`) bukan key asli dan tidak boleh ditulis di
file/log/chat; sistem menukarnya dengan key asli hanya saat backend
memanggil `generativelanguage.googleapis.com`. Bila setelah backend
lama jalan agent kembali menulis "(fallback, tanpa API key)" padahal
key masih aktif, restart backend lewat launcher ini (surrogate lama
bisa kedaluwarsa). `AUTOCLIPPER_YTDLP_NOCERT=1` di launcher hanya
untuk proxy self-signed VM — di server jangan dipakai.

## 5. Jalankan permanen (systemd)

```ini
# /etc/systemd/system/autoclipper.service
[Unit]
Description=Auto Clipper Backend
After=network.target

[Service]
User=autoclipper
WorkingDirectory=/opt/AutoClipper-Backend
EnvironmentFile=/opt/AutoClipper-Backend/.env
ExecStart=/opt/AutoClipper-Backend/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 27890
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now autoclipper
sudo systemctl status autoclipper
```

## 6. Update kode

```bash
cd /opt/AutoClipper-Backend
git pull
.venv/bin/pip install -r requirements.txt
sudo systemctl restart autoclipper
```

Data job (SQLite) dan hasil render (`data/`) tidak ikut `git pull`
— jangan hapus folder `data/` saat update.

## 7. Yang belum ada di backend ini

- Whisper lokal (butuh torch, berat) — caption YouTube dulu.
- Upload otomatis penuh via API (YouTube Data API OAuth, TikTok
  Posting API, Facebook Graph) — publish utama lewat Studio/Page/
  aplikasi, Buffer hanya cadangan.
- Deteksi wajah untuk skor thumbnail (butuh OpenCV/YuNet).
- Render lengkap Cheat Clip PRO (ASS karaoke, face tracking,
  NVENC/AMF/QSV) — render di sini potong + kanvas 1080x1920 saja,
  dengan layout split facecam-atas/gameplay-bawah bila facecam
  terdeteksi (Haar cascade, fallback full-frame bila tidak).
