import os

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes import router

load_dotenv()

TAGS = [
    {"name": "Auth", "description": "Login dan profil sesi aktif."},
    {"name": "Pengguna", "description": "Kelola akun, peran, dan daftar peran. Khusus Administrator."},
    {"name": "Kegiatan", "description": "Proposal ide, pengajuan, dan detail kegiatan."},
    {"name": "Persetujuan", "description": "Antrean tinjauan dan keputusan Product Manager."},
    {"name": "Pemilihan PIC", "description": "Voting, penunjukan langsung, dan penetapan PIC."},
    {"name": "Rencana & Kepanitiaan", "description": "Draft rencana oleh PIC dan daftar panitia."},
    {"name": "Pengumuman", "description": "Teks pengumuman manual Telegram dan konfirmasi baca."},
    {"name": "Kehadiran", "description": "Ketidakhadiran, rekap, finalisasi, dan ekspor CSV."},
    {"name": "Laporan & Evaluasi", "description": "Laporan kegiatan dan catatan evaluasi Monthly Meeting."},
    {"name": "Dashboard", "description": "Ringkasan peran pengguna yang sedang masuk."},
    {"name": "Sistem", "description": "Status kesehatan layanan."},
]

app = FastAPI(
    title="Gatherly API",
    version="1.0.0",
    docs_url="/docs",
    openapi_url="/api/openapi.json",
    openapi_tags=TAGS,
)

origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://gatherly.styapryga13.my.id",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)


@app.get("/api/health", tags=["Sistem"])
def health():
    return {"status": "ok"}
