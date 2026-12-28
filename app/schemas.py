from datetime import date, datetime

from pydantic import BaseModel, EmailStr, Field

PROPOSAL_STATUSES = ["Draft", "Menunggu Persetujuan", "Disetujui", "Ditolak", "Perlu Revisi"]
PLAN_STATUSES = ["Draft", "Menunggu Persetujuan", "Disetujui", "Ditolak", "Perlu Revisi"]
SELECTION_METHODS = ["VOTING", "PENUNJUKAN_LANGSUNG", "SUKARELA"]
ABSENCE_REASONS = ["SAKIT", "CUTI", "DINAS_LUAR", "KEPERLUAN_PRIBADI", "LAINNYA"]


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1)


class UserCreate(BaseModel):
    nama: str = Field(min_length=2, max_length=120)
    email: EmailStr
    subteam: str = Field(default="", max_length=60)
    peran: str = "Employee"
    password: str = Field(min_length=8)


class UserUpdate(BaseModel):
    nama: str | None = Field(default=None, min_length=2, max_length=120)
    subteam: str | None = Field(default=None, max_length=60)
    aktif: bool | None = None


class RoleUpdate(BaseModel):
    peran: str


class EventCreate(BaseModel):
    judul: str = Field(min_length=3, max_length=180)
    deskripsi: str = Field(min_length=10)
    estimasi_tanggal: date | None = None
    anggaran: int | None = Field(default=None, ge=0)
    lokasi: str | None = Field(default=None, max_length=160)


class EventUpdate(EventCreate):
    pass


class DecisionIn(BaseModel):
    keputusan: str
    catatan: str = ""


class SelectionCreate(BaseModel):
    metode: str
    batas_waktu: datetime | None = None


class CandidateIn(BaseModel):
    user_id: int | None = None
    pernyataan: str | None = None


class CloseSelectionIn(BaseModel):
    candidate_id: int | None = None


class AppointIn(BaseModel):
    user_id: int


class PlanIn(BaseModel):
    mulai: datetime
    selesai: datetime
    lokasi: str = Field(min_length=2, max_length=160)
    anggaran: int = Field(ge=0)
    agenda: str = Field(min_length=10)


class AbsenceIn(BaseModel):
    alasan: str
    catatan: str | None = None


class AttendancePatch(BaseModel):
    status: str
    alasan: str | None = None
    catatan: str | None = None


class ReportIn(BaseModel):
    ringkasan: str = ""
    rekap_ketidakhadiran: str = ""
    tautan_dokumentasi: str = Field(default="", max_length=400)


class EvaluationIn(BaseModel):
    ringkasan_diskusi: str = ""
    catatan_perbaikan: str = ""
    tanggal_monthly_meeting: date | None = None
