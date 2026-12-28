import csv
import io
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from . import schemas
from .db import get_db
from .models import (
    Approval,
    Attendance,
    Event,
    EventCommittee,
    EventEvaluation,
    EventPlan,
    EventReport,
    PicCandidate,
    PicSelection,
    PicVote,
    Role,
    User,
)
from .security import (
    active_users,
    current_user,
    hash_password,
    is_admin,
    is_pm,
    make_token,
    require_admin,
    require_pm,
    role_of,
    verify_password,
)

router = APIRouter(prefix="/api/v1")

ROLE_NAMES = ["Employee", "PIC", "Product Manager", "Administrator"]
HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
BULAN = [
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
]
ALASAN_LABEL = {
    "SAKIT": "Sakit",
    "CUTI": "Cuti",
    "DINAS_LUAR": "Dinas luar",
    "KEPERLUAN_PRIBADI": "Keperluan pribadi",
    "LAINNYA": "Lainnya",
}


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


def iso(dt):
    return dt.isoformat(timespec="seconds") if dt else None


def initials(name: str) -> str:
    parts = [p for p in name.split() if p]
    return "".join(p[0].upper() for p in parts[:2])


def fmt_tanggal(d: datetime | date) -> str:
    return f"{HARI[d.weekday()]}, {d.day} {BULAN[d.month - 1]} {d.year}"


def fmt_jam(d: datetime) -> str:
    return f"{d.hour:02d}.{d.minute:02d}"


def role_names(db) -> dict[int, str]:
    return dict(db.execute(select(Role.id, Role.name)).all())


def role_id(db, name: str) -> int:
    rid = db.scalar(select(Role.id).where(Role.name == name))
    if rid is None:
        raise HTTPException(422, f"Peran tidak dikenal: {name}")
    return rid


def user_brief(u: User, roles: dict) -> dict:
    return {
        "id": u.id,
        "nama": u.name,
        "email": u.email,
        "subteam": u.subteam,
        "peran": roles.get(u.role_id),
        "inisial": initials(u.name),
        "aktif": u.is_active,
    }


def me_out(db, user: User) -> dict:
    d = user_brief(user, role_names(db))
    d["terakhir_masuk"] = iso(user.last_login_at)
    return d


def event_or_404(db, event_id: int) -> Event:
    ev = db.get(Event, event_id)
    if ev is None:
        raise HTTPException(404, "Kegiatan tidak ditemukan.")
    return ev


def can_see_event(db, user: User, ev: Event) -> bool:
    if is_pm(db, user) or ev.proposer_id == user.id or ev.pic_user_id == user.id:
        return True
    return ev.status == "Disetujui" and ev.stage != "PROPOSAL"


def ensure_see_event(db, user: User, ev: Event):
    if not can_see_event(db, user, ev):
        raise HTTPException(403, "Anda tidak memiliki akses ke kegiatan ini.")


def is_event_pic(ev: Event, user: User) -> bool:
    return ev.pic_user_id == user.id


def ensure_pic(ev: Event, user: User, msg: str = "Hanya PIC kegiatan yang dapat melakukan aksi ini."):
    if not is_event_pic(ev, user):
        raise HTTPException(403, msg)


def latest_plan(db, event_id: int) -> EventPlan | None:
    return db.scalar(
        select(EventPlan).where(EventPlan.event_id == event_id).order_by(EventPlan.version.desc()).limit(1)
    )


def plan_note(db, plan: EventPlan) -> str | None:
    return db.scalar(
        select(Approval.note)
        .where(Approval.plan_id == plan.id, Approval.stage == "RENCANA")
        .order_by(Approval.created_at.desc(), Approval.id.desc())
        .limit(1)
    )


def plan_out(db, p: EventPlan, with_note: bool = True) -> dict:
    d = {
        "id": p.id,
        "versi": p.version,
        "mulai": iso(p.start_at),
        "selesai": iso(p.end_at),
        "lokasi": p.location,
        "anggaran": p.budget,
        "agenda": p.agenda,
        "status": p.status,
        "diajukan_pada": iso(p.submitted_at),
        "dibuat_pada": iso(p.created_at),
        "diperbarui_pada": iso(p.updated_at),
    }
    if with_note:
        d["catatan"] = plan_note(db, p)
    return d


def event_brief(db, ev: Event, roles: dict) -> dict:
    pengaju = db.get(User, ev.proposer_id)
    pic = db.get(User, ev.pic_user_id) if ev.pic_user_id else None
    lp = latest_plan(db, ev.id)
    return {
        "id": ev.id,
        "judul": ev.title,
        "deskripsi": ev.description,
        "status": ev.status,
        "tahap": ev.stage,
        "pengaju": user_brief(pengaju, roles) if pengaju else None,
        "pic": user_brief(pic, roles) if pic else None,
        "estimasi_tanggal": ev.estimated_date.isoformat() if ev.estimated_date else None,
        "anggaran": ev.budget,
        "lokasi": ev.location,
        "dibuat_pada": iso(ev.created_at),
        "diperbarui_pada": iso(ev.updated_at),
        "diumumkan_pada": iso(ev.announced_at),
        "rekap_final": ev.attendance_finalized_at is not None,
        "rencana_terbaru": plan_out(db, lp) if lp else None,
    }


def approval_out(db, a: Approval, roles: dict) -> dict:
    ev = db.get(Event, a.event_id)
    plan = db.get(EventPlan, a.plan_id) if a.plan_id else None
    creator = db.get(User, a.created_by) if a.created_by else None
    decider = db.get(User, a.decided_by) if a.decided_by else None
    return {
        "id": a.id,
        "tahap": a.stage,
        "status": a.status,
        "catatan": a.note,
        "dibuat_pada": iso(a.created_at),
        "diputuskan_pada": iso(a.decided_at),
        "diajukan_oleh": user_brief(creator, roles) if creator else None,
        "diputuskan_oleh": user_brief(decider, roles) if decider else None,
        "kegiatan": event_brief(db, ev, roles) if ev else None,
        "rencana": plan_out(db, plan, with_note=False) if plan else None,
    }


def committee_ids(db, event_id: int) -> list[int]:
    return list(
        db.execute(select(EventCommittee.user_id).where(EventCommittee.event_id == event_id)).scalars()
    )


def committee_users(db, event_id: int) -> list[User]:
    return list(
        db.execute(
            select(User)
            .join(EventCommittee, EventCommittee.user_id == User.id)
            .where(EventCommittee.event_id == event_id)
            .order_by(User.name)
        ).scalars()
    )


def selection_out(db, ev: Event, sel: PicSelection | None, viewer: User) -> dict | None:
    if sel is None:
        return None
    roles = role_names(db)
    candidates = list(
        db.execute(select(PicCandidate).where(PicCandidate.selection_id == sel.id).order_by(PicCandidate.id)).scalars()
    )
    votes = list(db.execute(select(PicVote).where(PicVote.selection_id == sel.id)).scalars())
    counts: dict[int, int] = {}
    for v in votes:
        counts[v.candidate_id] = counts.get(v.candidate_id, 0) + 1
    my_vote = next((v for v in votes if v.voter_id == viewer.id), None)
    show = is_pm(db, viewer) or sel.status == "SELESAI"
    total_users = db.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0
    cand_rows = []
    for c in candidates:
        u = db.get(User, c.user_id)
        cand_rows.append({
            "id": c.id,
            "user_id": c.user_id,
            "nama": u.name,
            "subteam": u.subteam,
            "inisial": initials(u.name),
            "sumber": c.source,
            "pernyataan": c.statement,
            "jumlah_suara": counts.get(c.id, 0) if show else None,
            "dipilih_saya": bool(my_vote and my_vote.candidate_id == c.id),
        })
    habis = bool(sel.closes_at and now() > sel.closes_at)
    return {
        "id": sel.id,
        "metode": sel.method,
        "status": sel.status,
        "batas_waktu": iso(sel.closes_at),
        "lewat_batas": habis,
        "dibuka_pada": iso(sel.created_at),
        "ditutup_pada": iso(sel.closed_at),
        "kandidat": cand_rows,
        "suara_saya": my_vote.candidate_id if my_vote else None,
        "total_suara": len(votes),
        "total_pemilih": total_users,
        "tampilkan_suara": show,
        "bisa_voting": sel.method == "VOTING" and sel.status == "DIBUKA" and not habis,
        "pemenang_user_id": ev.pic_user_id if sel.status == "SELESAI" else None,
    }


# ---------------------------------------------------------------- auth


@router.post("/auth/login", tags=["Auth"])
def login(body: schemas.LoginIn, db=Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.lower().strip()))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Email atau kata sandi salah.")
    if not user.is_active:
        raise HTTPException(403, "Akun Anda dinonaktifkan. Hubungi Administrator.")
    user.last_login_at = now()
    db.commit()
    return {"token": make_token(user.id), "pengguna": me_out(db, user)}


@router.get("/auth/me", tags=["Auth"])
def get_me(user: User = Depends(current_user), db=Depends(get_db)):
    return me_out(db, user)


# ---------------------------------------------------------------- users (admin)


@router.get("/roles", tags=["Pengguna"])
def list_roles(user: User = Depends(current_user)):
    return ROLE_NAMES


@router.get("/users", tags=["Pengguna"])
def list_users(q: str = "", peran: str = "", user: User = Depends(require_admin), db=Depends(get_db)):
    roles = role_names(db)
    rows = db.execute(select(User).order_by(User.name)).scalars().all()
    ql = q.strip().lower()
    out = []
    for u in rows:
        rn = roles.get(u.role_id)
        if peran and rn != peran:
            continue
        if ql and ql not in u.name.lower() and ql not in u.email.lower():
            continue
        d = user_brief(u, roles)
        d["terakhir_masuk"] = iso(u.last_login_at)
        out.append(d)
    return out


@router.post("/users", status_code=201, tags=["Pengguna"])
def create_user(body: schemas.UserCreate, user: User = Depends(require_admin), db=Depends(get_db)):
    email = body.email.lower().strip()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "Email sudah terdaftar.")
    u = User(
        name=body.nama.strip(),
        email=email,
        password_hash=hash_password(body.password),
        subteam=body.subteam.strip(),
        role_id=role_id(db, body.peran),
    )
    db.add(u)
    db.commit()
    d = user_brief(u, role_names(db))
    d["terakhir_masuk"] = None
    return d


@router.patch("/users/{user_id}", tags=["Pengguna"])
def update_user(user_id: int, body: schemas.UserUpdate, user: User = Depends(require_admin), db=Depends(get_db)):
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "Pengguna tidak ditemukan.")
    if body.nama is not None:
        u.name = body.nama.strip()
    if body.subteam is not None:
        u.subteam = body.subteam.strip()
    if body.aktif is not None:
        if u.id == user.id and not body.aktif:
            raise HTTPException(422, "Anda tidak dapat menonaktifkan akun sendiri.")
        u.is_active = body.aktif
    db.commit()
    d = user_brief(u, role_names(db))
    d["terakhir_masuk"] = iso(u.last_login_at)
    return d


@router.patch("/users/{user_id}/role", tags=["Pengguna"])
def update_user_role(user_id: int, body: schemas.RoleUpdate, user: User = Depends(require_admin), db=Depends(get_db)):
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "Pengguna tidak ditemukan.")
    new_id = role_id(db, body.peran)
    admin_rid = role_id(db, "Administrator")
    if u.role_id == admin_rid and new_id != admin_rid:
        admins = db.scalar(select(func.count(User.id)).where(User.role_id == admin_rid, User.is_active.is_(True))) or 0
        if admins <= 1:
            raise HTTPException(422, "Administrator aktif terakhir tidak dapat diubah perannya.")
    u.role_id = new_id
    db.commit()
    d = user_brief(u, role_names(db))
    d["terakhir_masuk"] = iso(u.last_login_at)
    return d


# ---------------------------------------------------------------- events / proposals


def proposal_visible_query(user: User, db):
    stmt = select(Event).order_by(Event.created_at.desc(), Event.id.desc())
    if is_pm(db, user):
        return stmt
    return stmt.where(Event.proposer_id == user.id)


@router.get("/events", tags=["Kegiatan"])
def list_events(scope: str = "kegiatan", user: User = Depends(current_user), db=Depends(get_db)):
    roles = role_names(db)
    if scope == "proposal":
        if is_admin(db, user):
            return []
        return [event_brief(db, ev, roles) for ev in db.execute(proposal_visible_query(user, db)).scalars()]
    stmt = (
        select(Event)
        .where(Event.status == "Disetujui", Event.stage != "PROPOSAL")
        .order_by(Event.updated_at.desc())
    )
    if is_admin(db, user):
        stmt = stmt.where(or_(Event.pic_user_id == user.id, Event.proposer_id == user.id))
    return [event_brief(db, ev, roles) for ev in db.execute(stmt).scalars()]


@router.post("/events", status_code=201, tags=["Kegiatan"])
def create_event(body: schemas.EventCreate, user: User = Depends(current_user), db=Depends(get_db)):
    if is_admin(db, user):
        raise HTTPException(403, "Administrator tidak membuat proposal kegiatan.")
    ev = Event(
        title=body.judul.strip(),
        description=body.deskripsi.strip(),
        proposer_id=user.id,
        status="Draft",
        stage="PROPOSAL",
        estimated_date=body.estimasi_tanggal,
        budget=body.anggaran,
        location=(body.lokasi or "").strip() or None,
    )
    db.add(ev)
    db.commit()
    return event_brief(db, ev, role_names(db))


def editable_proposal(db, user: User, ev: Event):
    if ev.proposer_id != user.id:
        raise HTTPException(403, "Hanya pengaju yang dapat mengubah proposal ini.")
    if ev.status not in ("Draft", "Perlu Revisi"):
        raise HTTPException(409, "Proposal hanya dapat diubah saat berstatus Draft atau Perlu Revisi.")


@router.get("/events/{event_id}", tags=["Kegiatan"])
def get_event(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_see_event(db, user, ev)
    roles = role_names(db)
    d = event_brief(db, ev, roles)
    plans = db.execute(select(EventPlan).where(EventPlan.event_id == ev.id).order_by(EventPlan.version.desc())).scalars().all()
    d["rencana"] = [plan_out(db, p) for p in plans]
    d["panitia"] = [user_brief(u, roles) for u in committee_users(db, ev.id)]
    approvals = db.execute(
        select(Approval).where(Approval.event_id == ev.id).order_by(Approval.created_at.desc(), Approval.id.desc())
    ).scalars().all()
    d["riwayat_persetujuan"] = [approval_out(db, a, roles) for a in approvals]
    sel = db.scalar(select(PicSelection).where(PicSelection.event_id == ev.id).order_by(PicSelection.id.desc()).limit(1))
    d["pemilihan_pic"] = selection_out(db, ev, sel, user)
    d["izin"] = {
        "ubah_proposal": ev.proposer_id == user.id and ev.status in ("Draft", "Perlu Revisi"),
        "kelola_kegiatan": is_event_pic(ev, user),
        "kelola_pemilihan": is_pm(db, user),
        "sunting_laporan": is_event_pic(ev, user),
    }
    return d


@router.patch("/events/{event_id}", tags=["Kegiatan"])
def update_event(event_id: int, body: schemas.EventUpdate, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    editable_proposal(db, user, ev)
    ev.title = body.judul.strip()
    ev.description = body.deskripsi.strip()
    ev.estimated_date = body.estimasi_tanggal
    ev.budget = body.anggaran
    ev.location = (body.lokasi or "").strip() or None
    db.commit()
    return event_brief(db, ev, role_names(db))


@router.delete("/events/{event_id}", status_code=204, tags=["Kegiatan"])
def delete_event(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    if ev.proposer_id != user.id or ev.status != "Draft":
        raise HTTPException(409, "Hanya proposal Draft milik pengaju yang dapat dihapus.")
    db.delete(ev)
    db.commit()
    return Response(status_code=204)


@router.post("/events/{event_id}/submit", tags=["Kegiatan"])
def submit_event(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    editable_proposal(db, user, ev)
    if len(ev.title.strip()) < 3 or len(ev.description.strip()) < 10:
        raise HTTPException(422, "Judul dan deskripsi proposal wajib diisi dengan lengkap.")
    ev.status = "Menunggu Persetujuan"
    db.add(Approval(event_id=ev.id, stage="PROPOSAL", status="Menunggu Persetujuan", created_by=user.id))
    db.commit()
    return event_brief(db, ev, role_names(db))


# ---------------------------------------------------------------- approvals (PM)


@router.get("/approvals", tags=["Persetujuan"])
def list_approvals(status: str = "menunggu", user: User = Depends(require_pm), db=Depends(get_db)):
    roles = role_names(db)
    stmt = select(Approval).order_by(Approval.created_at.desc(), Approval.id.desc())
    if status == "menunggu":
        stmt = stmt.where(Approval.status == "Menunggu Persetujuan")
    else:
        stmt = stmt.where(Approval.status != "Menunggu Persetujuan")
    return [approval_out(db, a, roles) for a in db.execute(stmt).scalars()]


@router.get("/approvals/{approval_id}", tags=["Persetujuan"])
def get_approval(approval_id: int, user: User = Depends(require_pm), db=Depends(get_db)):
    a = db.get(Approval, approval_id)
    if a is None:
        raise HTTPException(404, "Dokumen persetujuan tidak ditemukan.")
    return approval_out(db, a, role_names(db))


@router.post("/approvals/{approval_id}/decision", tags=["Persetujuan"])
def decide_approval(approval_id: int, body: schemas.DecisionIn, user: User = Depends(require_pm), db=Depends(get_db)):
    a = db.get(Approval, approval_id)
    if a is None:
        raise HTTPException(404, "Dokumen persetujuan tidak ditemukan.")
    if a.status != "Menunggu Persetujuan":
        raise HTTPException(409, "Dokumen ini sudah diputuskan.")
    keputusan = body.keputusan.upper()
    if keputusan not in ("SETUJUI", "TOLAK", "REVISI"):
        raise HTTPException(422, "Keputusan tidak dikenal.")
    catatan = (body.catatan or "").strip()
    if keputusan in ("TOLAK", "REVISI") and not catatan:
        raise HTTPException(422, "Catatan wajib diisi saat menolak atau meminta revisi.")
    ev = event_or_404(db, a.event_id)
    status_map = {"SETUJUI": "Disetujui", "TOLAK": "Ditolak", "REVISI": "Perlu Revisi"}
    a.status = status_map[keputusan]
    a.note = catatan or None
    a.decided_by = user.id
    a.decided_at = now()
    if a.stage == "PROPOSAL":
        ev.status = a.status
        if keputusan == "SETUJUI":
            ev.stage = "PEMILIHAN_PIC"
            existing = set(committee_ids(db, ev.id))
            for u in active_users(db):
                if u.id not in existing:
                    db.add(EventCommittee(event_id=ev.id, user_id=u.id))
    else:
        plan = db.get(EventPlan, a.plan_id) if a.plan_id else None
        if plan is None:
            raise HTTPException(409, "Rencana yang direview tidak ditemukan.")
        plan.status = a.status
    db.commit()
    return approval_out(db, a, role_names(db))


# ---------------------------------------------------------------- PIC selection


def selection_for_update(db, ev: Event) -> PicSelection:
    sel = db.scalar(select(PicSelection).where(PicSelection.event_id == ev.id).order_by(PicSelection.id.desc()).limit(1))
    if sel is None:
        raise HTTPException(404, "Belum ada sesi pemilihan PIC untuk kegiatan ini.")
    return sel


@router.get("/pic-selections", tags=["Pemilihan PIC"])
def list_active_selections(user: User = Depends(current_user), db=Depends(get_db)):
    roles = role_names(db)
    rows = db.execute(
        select(PicSelection, Event)
        .join(Event, Event.id == PicSelection.event_id)
        .where(Event.stage == "PEMILIHAN_PIC")
        .order_by(PicSelection.id.desc())
    ).all()
    out = []
    for sel, ev in rows:
        d = selection_out(db, ev, sel, user)
        d["kegiatan"] = event_brief(db, ev, roles)
        out.append(d)
    return out


@router.get("/events/{event_id}/pic-selection", tags=["Pemilihan PIC"])
def get_selection(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_see_event(db, user, ev)
    sel = db.scalar(select(PicSelection).where(PicSelection.event_id == ev.id).order_by(PicSelection.id.desc()).limit(1))
    return {"kegiatan": event_brief(db, ev, role_names(db)), "pemilihan": selection_out(db, ev, sel, user)}


@router.post("/events/{event_id}/pic-selection", status_code=201, tags=["Pemilihan PIC"])
def open_selection(event_id: int, body: schemas.SelectionCreate, user: User = Depends(require_pm), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    if ev.status != "Disetujui" or ev.stage != "PEMILIHAN_PIC":
        raise HTTPException(409, "Pemilihan PIC hanya dapat dibuka setelah proposal disetujui dan sebelum PIC ditetapkan.")
    if body.metode not in schemas.SELECTION_METHODS:
        raise HTTPException(422, "Metode pemilihan tidak dikenal.")
    if db.scalar(
        select(PicSelection.id).where(PicSelection.event_id == ev.id, PicSelection.status == "DIBUKA")
    ):
        raise HTTPException(409, "Masih ada sesi pemilihan yang terbuka.")
    batas = body.batas_waktu
    if body.metode != "PENUNJUKAN_LANGSUNG" and batas is None:
        batas = now() + timedelta(days=3)
    sel = PicSelection(event_id=ev.id, method=body.metode, status="DIBUKA", closes_at=batas, created_by=user.id)
    db.add(sel)
    db.commit()
    return selection_out(db, ev, sel, user)


@router.post("/events/{event_id}/pic-selection/candidates", status_code=201, tags=["Pemilihan PIC"])
def add_candidate(event_id: int, body: schemas.CandidateIn, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    sel = selection_for_update(db, ev)
    if sel.status != "DIBUKA":
        raise HTTPException(409, "Sesi pemilihan sudah ditutup.")
    if ev.stage != "PEMILIHAN_PIC":
        raise HTTPException(409, "Tahap pemilihan PIC sudah berakhir.")
    if sel.method == "PENUNJUKAN_LANGSUNG":
        raise HTTPException(409, "Metode penunjukan langsung tidak memakai pendaftaran kandidat.")
    pm = is_pm(db, user)
    target_id = (body.user_id or user.id) if pm else user.id
    source = "DIUSULKAN" if pm else "SUKARELA"
    if sel.method == "SUKARELA" and not pm and target_id != user.id:
        raise HTTPException(403, "Anda hanya dapat mendaftarkan diri sendiri sebagai calon PIC.")
    target = db.get(User, target_id)
    if target is None or not target.is_active:
        raise HTTPException(422, "Pengguna tidak ditemukan atau tidak aktif.")
    if db.scalar(select(PicCandidate.id).where(PicCandidate.selection_id == sel.id, PicCandidate.user_id == target_id)):
        raise HTTPException(409, "Pengguna ini sudah menjadi kandidat.")
    db.add(PicCandidate(selection_id=sel.id, user_id=target_id, source=source, statement=(body.pernyataan or "").strip() or None))
    db.commit()
    return selection_out(db, ev, sel, user)


@router.post("/events/{event_id}/pic-selection/candidates/{candidate_id}/vote", tags=["Pemilihan PIC"])
def vote_candidate(event_id: int, candidate_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    sel = selection_for_update(db, ev)
    if sel.method != "VOTING":
        raise HTTPException(409, "Voting hanya tersedia untuk metode Voting.")
    if sel.status != "DIBUKA":
        raise HTTPException(409, "Voting sudah ditutup.")
    if sel.closes_at and now() > sel.closes_at:
        raise HTTPException(409, "Batas waktu voting sudah lewat.")
    cand = db.get(PicCandidate, candidate_id)
    if cand is None or cand.selection_id != sel.id:
        raise HTTPException(404, "Kandidat tidak ditemukan pada sesi ini.")
    vote = db.scalar(select(PicVote).where(PicVote.selection_id == sel.id, PicVote.voter_id == user.id))
    if vote is None:
        vote = PicVote(selection_id=sel.id, voter_id=user.id, candidate_id=cand.id)
        db.add(vote)
    else:
        vote.candidate_id = cand.id
        vote.updated_at = now()
    db.commit()
    return selection_out(db, ev, sel, user)


@router.delete("/events/{event_id}/pic-selection/vote", tags=["Pemilihan PIC"])
def clear_vote(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    sel = selection_for_update(db, ev)
    if sel.status != "DIBUKA" or sel.method != "VOTING":
        raise HTTPException(409, "Suara tidak dapat diubah karena voting sudah ditutup.")
    if sel.closes_at and now() > sel.closes_at:
        raise HTTPException(409, "Batas waktu voting sudah lewat.")
    db.execute(delete(PicVote).where(PicVote.selection_id == sel.id, PicVote.voter_id == user.id))
    db.commit()
    return selection_out(db, ev, sel, user)


def assign_pic(db, ev: Event, sel: PicSelection, user_id: int):
    target = db.get(User, user_id)
    if target is None or not target.is_active:
        raise HTTPException(422, "Pengguna tidak ditemukan atau tidak aktif.")
    ev.pic_user_id = target.id
    ev.stage = "RENCANA"
    sel.status = "SELESAI"
    sel.closed_at = now()


@router.post("/events/{event_id}/pic-selection/appoint", tags=["Pemilihan PIC"])
def appoint_pic(event_id: int, body: schemas.AppointIn, user: User = Depends(require_pm), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    if ev.status != "Disetujui" or ev.stage != "PEMILIHAN_PIC":
        raise HTTPException(409, "PIC hanya dapat ditetapkan saat tahap pemilihan PIC.")
    sel = db.scalar(
        select(PicSelection).where(PicSelection.event_id == ev.id, PicSelection.status == "DIBUKA").order_by(PicSelection.id.desc()).limit(1)
    )
    if sel is not None and sel.method != "PENUNJUKAN_LANGSUNG":
        raise HTTPException(409, "Sesi pemilihan lain sedang terbuka. Tutup sesi tersebut sebelum menunjuk langsung.")
    if sel is None:
        sel = PicSelection(event_id=ev.id, method="PENUNJUKAN_LANGSUNG", status="DIBUKA", created_by=user.id)
        db.add(sel)
        db.flush()
    target = db.get(User, body.user_id)
    if target is None or not target.is_active:
        raise HTTPException(422, "Pengguna tidak ditemukan atau tidak aktif.")
    if not db.scalar(select(PicCandidate.id).where(PicCandidate.selection_id == sel.id, PicCandidate.user_id == target.id)):
        db.add(PicCandidate(selection_id=sel.id, user_id=target.id, source="PENUNJUKAN_LANGSUNG"))
    assign_pic(db, ev, sel, target.id)
    db.commit()
    return selection_out(db, ev, sel, user)


@router.post("/events/{event_id}/pic-selection/close", tags=["Pemilihan PIC"])
def close_selection(event_id: int, body: schemas.CloseSelectionIn, user: User = Depends(require_pm), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    sel = selection_for_update(db, ev)
    if sel.status != "DIBUKA":
        raise HTTPException(409, "Sesi pemilihan sudah ditutup.")
    if sel.method == "PENUNJUKAN_LANGSUNG":
        raise HTTPException(409, "Gunakan penunjukan langsung untuk menetapkan PIC.")
    candidates = list(db.execute(select(PicCandidate).where(PicCandidate.selection_id == sel.id)).scalars())
    if not candidates:
        raise HTTPException(422, "Belum ada kandidat pada sesi ini.")
    winner: PicCandidate | None = None
    if body.candidate_id is not None:
        winner = next((c for c in candidates if c.id == body.candidate_id), None)
        if winner is None:
            raise HTTPException(422, "Kandidat yang dipilih tidak ada pada sesi ini.")
    elif len(candidates) == 1:
        winner = candidates[0]
    elif sel.method == "VOTING":
        counts = dict(
            db.execute(
                select(PicVote.candidate_id, func.count(PicVote.id))
                .where(PicVote.selection_id == sel.id)
                .group_by(PicVote.candidate_id)
            ).all()
        )
        if not counts:
            raise HTTPException(422, "Belum ada suara yang masuk. Tetapkan pemenang secara eksplisit.")
        top = max(counts.values())
        leaders = [c for c in candidates if counts.get(c.id, 0) == top]
        if len(leaders) > 1:
            raise HTTPException(409, "Perolehan suara seri. Tetapkan pemenang secara eksplisit.")
        winner = leaders[0]
    else:
        raise HTTPException(422, "Pilih kandidat yang akan ditetapkan sebagai PIC.")
    assign_pic(db, ev, sel, winner.user_id)
    db.commit()
    return selection_out(db, ev, sel, user)


# ---------------------------------------------------------------- plans, committee, announcement


@router.get("/events/{event_id}/plans", tags=["Rencana & Kepanitiaan"])
def list_plans(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_see_event(db, user, ev)
    rows = db.execute(select(EventPlan).where(EventPlan.event_id == ev.id).order_by(EventPlan.version.desc())).scalars()
    return [plan_out(db, p) for p in rows]


def validate_plan_period(body: schemas.PlanIn):
    if body.selesai <= body.mulai:
        raise HTTPException(422, "Waktu selesai harus setelah waktu mulai.")


@router.post("/events/{event_id}/plans", status_code=201, tags=["Rencana & Kepanitiaan"])
def create_plan(event_id: int, body: schemas.PlanIn, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_pic(ev, user)
    if ev.announced_at is not None:
        raise HTTPException(409, "Kegiatan sudah diumumkan. Rencana tidak dapat diubah.")
    validate_plan_period(body)
    lp = latest_plan(db, ev.id)
    if lp is not None:
        if lp.status == "Draft":
            raise HTTPException(409, "Draft rencana sudah ada. Ubah draft tersebut.")
        if lp.status in ("Menunggu Persetujuan", "Disetujui"):
            raise HTTPException(409, "Rencana terbaru belum dapat diganti.")
    plan = EventPlan(
        event_id=ev.id,
        version=(lp.version + 1) if lp else 1,
        start_at=body.mulai,
        end_at=body.selesai,
        location=body.lokasi.strip(),
        budget=body.anggaran,
        agenda=body.agenda.strip(),
        status="Draft",
        created_by=user.id,
    )
    db.add(plan)
    db.commit()
    return plan_out(db, plan)


@router.patch("/events/{event_id}/plans/{plan_id}", tags=["Rencana & Kepanitiaan"])
def update_plan(event_id: int, plan_id: int, body: schemas.PlanIn, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_pic(ev, user)
    if ev.announced_at is not None:
        raise HTTPException(409, "Kegiatan sudah diumumkan. Rencana tidak dapat diubah.")
    plan = db.get(EventPlan, plan_id)
    if plan is None or plan.event_id != ev.id:
        raise HTTPException(404, "Rencana tidak ditemukan.")
    if plan.status != "Draft":
        raise HTTPException(409, "Hanya rencana berstatus Draft yang dapat diubah.")
    validate_plan_period(body)
    plan.start_at = body.mulai
    plan.end_at = body.selesai
    plan.location = body.lokasi.strip()
    plan.budget = body.anggaran
    plan.agenda = body.agenda.strip()
    db.commit()
    return plan_out(db, plan)


@router.post("/events/{event_id}/plans/{plan_id}/submit", tags=["Rencana & Kepanitiaan"])
def submit_plan(event_id: int, plan_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_pic(ev, user)
    if ev.announced_at is not None:
        raise HTTPException(409, "Kegiatan sudah diumumkan.")
    plan = db.get(EventPlan, plan_id)
    if plan is None or plan.event_id != ev.id:
        raise HTTPException(404, "Rencana tidak ditemukan.")
    if plan.status != "Draft":
        raise HTTPException(409, "Hanya rencana berstatus Draft yang dapat diajukan.")
    plan.status = "Menunggu Persetujuan"
    plan.submitted_at = now()
    db.add(Approval(event_id=ev.id, plan_id=plan.id, stage="RENCANA", status="Menunggu Persetujuan", created_by=user.id))
    db.commit()
    return plan_out(db, plan)


@router.get("/events/{event_id}/committees", tags=["Rencana & Kepanitiaan"])
def list_committees(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_see_event(db, user, ev)
    roles = role_names(db)
    return [user_brief(u, roles) for u in committee_users(db, ev.id)]


def announcement_text(ev: Event, plan: EventPlan, pic: User | None) -> str:
    return (
        f"Halo rekan tim IT!\n\n"
        f"Kegiatan \"{ev.title}\" akan diadakan pada:\n"
        f"Hari, tanggal: {fmt_tanggal(plan.start_at)}\n"
        f"Waktu: {fmt_jam(plan.start_at)} - {fmt_jam(plan.end_at)} WIB\n"
        f"Lokasi: {plan.location}\n"
        f"PIC: {pic.name if pic else '-'}\n\n"
        f"Agenda:\n{plan.agenda}\n\n"
        f"Semua anggota dianggap hadir secara default. Jika berhalangan, sampaikan ketidakhadiran Anda di Gatherly.\n\n"
        f"Sampai jumpa di sana!"
    )


@router.get("/events/{event_id}/announcement", tags=["Pengumuman"])
def get_announcement(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_see_event(db, user, ev)
    lp = latest_plan(db, ev.id)
    pic = db.get(User, ev.pic_user_id) if ev.pic_user_id else None
    return {
        "teks": announcement_text(ev, lp, pic) if lp else "",
        "dapat_diumumkan": bool(
            is_event_pic(ev, user) and lp and lp.status == "Disetujui" and ev.announced_at is None and ev.stage == "RENCANA"
        ),
        "diumumkan_pada": iso(ev.announced_at),
        "rencana_status": lp.status if lp else None,
    }


@router.post("/events/{event_id}/announcement/acknowledge", tags=["Pengumuman"])
def acknowledge_announcement(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_pic(ev, user)
    if ev.announced_at is not None:
        raise HTTPException(409, "Kegiatan sudah ditandai diumumkan.")
    lp = latest_plan(db, ev.id)
    if lp is None or lp.status != "Disetujui":
        raise HTTPException(409, "Rencana akhir harus disetujui Product Manager sebelum pengumuman.")
    ev.announced_at = now()
    ev.stage = "DIUMUMKAN"
    db.commit()
    return get_announcement(event_id, user, db)


# ---------------------------------------------------------------- attendance


def attendance_rows(db, ev: Event) -> list[dict]:
    rows = {a.user_id: a for a in db.execute(select(Attendance).where(Attendance.event_id == ev.id)).scalars()}
    out = []
    for u in committee_users(db, ev.id):
        a = rows.get(u.id)
        out.append({
            "user_id": u.id,
            "nama": u.name,
            "subteam": u.subteam,
            "inisial": initials(u.name),
            "status": "TIDAK_HADIR" if a else "HADIR",
            "alasan": a.reason if a else None,
            "catatan": a.note if a else None,
            "diperbarui_pada": iso(a.updated_at) if a else None,
        })
    return out


def attendance_summary(rows: list[dict]) -> dict:
    hadir = sum(1 for r in rows if r["status"] == "HADIR")
    return {"total": len(rows), "hadir": hadir, "tidak_hadir": len(rows) - hadir}


def ensure_announced(ev: Event):
    if ev.announced_at is None:
        raise HTTPException(409, "Kehadiran tersedia setelah kegiatan diumumkan.")


@router.get("/attendance", tags=["Kehadiran"])
def list_attendance_events(user: User = Depends(current_user), db=Depends(get_db)):
    roles = role_names(db)
    if is_admin(db, user) and not is_pm(db, user):
        return []
    stmt = select(Event).where(Event.announced_at.is_not(None)).order_by(Event.announced_at.desc())
    out = []
    for ev in db.execute(stmt).scalars():
        d = event_brief(db, ev, roles)
        mine = db.scalar(select(Attendance).where(Attendance.event_id == ev.id, Attendance.user_id == user.id))
        d["status_saya"] = "TIDAK_HADIR" if mine else "HADIR"
        d["alasan_saya"] = mine.reason if mine else None
        if is_pm(db, user) or is_event_pic(ev, user):
            d["ringkasan"] = attendance_summary(attendance_rows(db, ev))
        out.append(d)
    return out


@router.get("/events/{event_id}/attendance", tags=["Kehadiran"])
def get_attendance(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_see_event(db, user, ev)
    ensure_announced(ev)
    rows = attendance_rows(db, ev)
    mine = next((r for r in rows if r["user_id"] == user.id), None)
    full = is_pm(db, user) or is_event_pic(ev, user)
    out = {
        "final": ev.attendance_finalized_at is not None,
        "dibuka": True,
        "saya": mine or {"user_id": user.id, "status": "HADIR", "alasan": None, "catatan": None},
    }
    if full:
        out["ringkasan"] = attendance_summary(rows)
        out["daftar"] = rows
    else:
        out["ringkasan"] = attendance_summary(rows)
    return out


def upsert_absence(db, ev: Event, user_id: int, alasan: str, catatan: str | None):
    if alasan not in schemas.ABSENCE_REASONS:
        raise HTTPException(422, "Alasan ketidakhadiran tidak dikenal.")
    row = db.scalar(select(Attendance).where(Attendance.event_id == ev.id, Attendance.user_id == user_id))
    if row is None:
        row = Attendance(event_id=ev.id, user_id=user_id, status="TIDAK_HADIR", reason=alasan, note=(catatan or "").strip() or None)
        db.add(row)
    else:
        row.reason = alasan
        row.note = (catatan or "").strip() or None
        row.updated_at = now()
    return row


@router.put("/events/{event_id}/attendance/me", tags=["Kehadiran"])
def set_my_absence(event_id: int, body: schemas.AbsenceIn, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_announced(ev)
    if ev.attendance_finalized_at is not None:
        raise HTTPException(409, "Rekap kehadiran sudah difinalisasi PIC.")
    if user.id not in committee_ids(db, ev.id):
        raise HTTPException(403, "Hanya panitia kegiatan yang dapat menyampaikan ketidakhadiran.")
    upsert_absence(db, ev, user.id, body.alasan, body.catatan)
    db.commit()
    return get_attendance(event_id, user, db)


@router.delete("/events/{event_id}/attendance/me", tags=["Kehadiran"])
def clear_my_absence(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_announced(ev)
    if ev.attendance_finalized_at is not None:
        raise HTTPException(409, "Rekap kehadiran sudah difinalisasi PIC.")
    db.execute(delete(Attendance).where(Attendance.event_id == ev.id, Attendance.user_id == user.id))
    db.commit()
    return get_attendance(event_id, user, db)


@router.patch("/events/{event_id}/attendance/{user_id}", tags=["Kehadiran"])
def correct_attendance(event_id: int, user_id: int, body: schemas.AttendancePatch, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_pic(ev, user)
    ensure_announced(ev)
    if ev.attendance_finalized_at is not None:
        raise HTTPException(409, "Rekap kehadiran sudah difinalisasi.")
    if user_id not in committee_ids(db, ev.id):
        raise HTTPException(404, "Anggota tidak terdaftar sebagai panitia kegiatan ini.")
    if body.status == "HADIR":
        db.execute(delete(Attendance).where(Attendance.event_id == ev.id, Attendance.user_id == user_id))
    elif body.status == "TIDAK_HADIR":
        if body.alasan not in schemas.ABSENCE_REASONS:
            raise HTTPException(422, "Alasan ketidakhadiran wajib dipilih.")
        upsert_absence(db, ev, user_id, body.alasan, body.catatan)
    else:
        raise HTTPException(422, "Status kehadiran tidak dikenal.")
    db.commit()
    rows = attendance_rows(db, ev)
    return {"ringkasan": attendance_summary(rows), "daftar": rows, "final": False}


def recap_text(rows: list[dict]) -> str:
    absent = [r for r in rows if r["status"] == "TIDAK_HADIR"]
    if not absent:
        return "Tidak ada ketidakhadiran tercatat. Seluruh panitia hadir."
    lines = [f"{r['nama']} ({ALASAN_LABEL.get(r['alasan'], r['alasan'])})" + (f": {r['catatan']}" if r["catatan"] else "") for r in absent]
    return "\n".join(lines)


@router.post("/events/{event_id}/attendance/finalize", tags=["Kehadiran"])
def finalize_attendance(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_pic(ev, user)
    ensure_announced(ev)
    if ev.attendance_finalized_at is not None:
        raise HTTPException(409, "Rekap kehadiran sudah difinalisasi.")
    ev.attendance_finalized_at = now()
    rows = attendance_rows(db, ev)
    summary = attendance_summary(rows)
    report = db.scalar(select(EventReport).where(EventReport.event_id == ev.id))
    if report is None:
        db.add(EventReport(
            event_id=ev.id,
            summary="",
            absence_recap=(
                f"Total panitia: {summary['total']}. Hadir: {summary['hadir']}. Tidak hadir: {summary['tidak_hadir']}.\n"
                + recap_text(rows)
            ),
            documentation_url="",
            status="Draft",
            created_by=user.id,
        ))
    db.commit()
    return {"final": True, "ringkasan": summary, "daftar": rows}


@router.get("/events/{event_id}/attendance/export", tags=["Kehadiran"])
def export_attendance(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_announced(ev)
    if not (is_event_pic(ev, user) or is_pm(db, user)):
        raise HTTPException(403, "Hanya PIC atau Product Manager yang dapat mengekspor rekap.")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Nama", "Subteam", "Status", "Alasan", "Catatan", "Diperbarui"])
    for r in attendance_rows(db, ev):
        w.writerow([
            r["nama"], r["subteam"], "Hadir" if r["status"] == "HADIR" else "Tidak hadir",
            ALASAN_LABEL.get(r["alasan"], "") if r["alasan"] else "", r["catatan"] or "", r["diperbarui_pada"] or "",
        ])
    return Response(
        content="\ufeff" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="rekap-kehadiran-{ev.id}.csv"'},
    )


# ---------------------------------------------------------------- reports & evaluations


def report_out(r: EventReport | None) -> dict:
    if r is None:
        return {"status": "Belum dibuat", "ringkasan": "", "rekap_ketidakhadiran": "", "tautan_dokumentasi": "", "difinalisasi_pada": None}
    return {
        "status": r.status,
        "ringkasan": r.summary,
        "rekap_ketidakhadiran": r.absence_recap,
        "tautan_dokumentasi": r.documentation_url,
        "difinalisasi_pada": iso(r.finalized_at),
        "diperbarui_pada": iso(r.updated_at),
    }


def evaluation_out(e: EventEvaluation | None) -> dict | None:
    if e is None:
        return None
    return {
        "ringkasan_diskusi": e.discussion_summary,
        "catatan_perbaikan": e.improvement_notes,
        "tanggal_monthly_meeting": e.meeting_date.isoformat() if e.meeting_date else None,
        "diperbarui_pada": iso(e.updated_at),
    }


@router.get("/reports", tags=["Laporan & Evaluasi"])
def list_reports(user: User = Depends(current_user), db=Depends(get_db)):
    roles = role_names(db)
    if is_admin(db, user) and not is_pm(db, user):
        return []
    stmt = select(Event).where(Event.announced_at.is_not(None)).order_by(Event.announced_at.desc())
    if not is_pm(db, user):
        stmt = stmt.where(Event.pic_user_id == user.id)
    out = []
    for ev in db.execute(stmt).scalars():
        d = event_brief(db, ev, roles)
        rep = db.scalar(select(EventReport).where(EventReport.event_id == ev.id))
        evl = db.scalar(select(EventEvaluation).where(EventEvaluation.event_id == ev.id))
        d["status_laporan"] = rep.status if rep else "Belum dibuat"
        d["ada_evaluasi"] = evl is not None
        out.append(d)
    return out


def ensure_report_access(db, ev: Event, user: User):
    if not (is_pm(db, user) or is_event_pic(ev, user)):
        raise HTTPException(403, "Hanya PIC atau Product Manager yang dapat melihat laporan.")


@router.get("/events/{event_id}/report", tags=["Laporan & Evaluasi"])
def get_report(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_announced(ev)
    ensure_report_access(db, ev, user)
    rows = attendance_rows(db, ev)
    rep = db.scalar(select(EventReport).where(EventReport.event_id == ev.id))
    evl = db.scalar(select(EventEvaluation).where(EventEvaluation.event_id == ev.id))
    return {
        "kegiatan": event_brief(db, ev, role_names(db)),
        "laporan": report_out(rep),
        "evaluasi": evaluation_out(evl),
        "ringkasan_kehadiran": attendance_summary(rows),
        "daftar_tidak_hadir": [r for r in rows if r["status"] == "TIDAK_HADIR"],
        "rekap_otomatis": recap_text(rows),
        "izin": {
            "sunting": is_event_pic(ev, user) and (rep is None or rep.status != "Final"),
            "sunting_evaluasi": is_event_pic(ev, user),
            "finalkan": is_event_pic(ev, user) and rep is not None and rep.status != "Final",
        },
    }


@router.put("/events/{event_id}/report", tags=["Laporan & Evaluasi"])
def save_report(event_id: int, body: schemas.ReportIn, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_announced(ev)
    ensure_pic(ev, user)
    rep = db.scalar(select(EventReport).where(EventReport.event_id == ev.id))
    if rep is not None and rep.status == "Final":
        raise HTTPException(409, "Laporan sudah difinalisasi dan tidak dapat diubah.")
    if rep is None:
        rep = EventReport(event_id=ev.id, created_by=user.id)
        db.add(rep)
    rep.summary = body.ringkasan.strip()
    rep.absence_recap = body.rekap_ketidakhadiran.strip()
    rep.documentation_url = body.tautan_dokumentasi.strip()
    rep.updated_at = now()
    db.commit()
    return report_out(rep)


@router.post("/events/{event_id}/report/finalize", tags=["Laporan & Evaluasi"])
def finalize_report(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_announced(ev)
    ensure_pic(ev, user)
    rep = db.scalar(select(EventReport).where(EventReport.event_id == ev.id))
    if rep is None or not rep.summary.strip():
        raise HTTPException(422, "Isi ringkasan laporan sebelum finalisasi.")
    if rep.status == "Final":
        raise HTTPException(409, "Laporan sudah difinalisasi.")
    rep.status = "Final"
    rep.finalized_at = now()
    ev.stage = "SELESAI"
    db.commit()
    return report_out(rep)


@router.get("/events/{event_id}/evaluation", tags=["Laporan & Evaluasi"])
def get_evaluation(event_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_announced(ev)
    ensure_report_access(db, ev, user)
    return evaluation_out(db.scalar(select(EventEvaluation).where(EventEvaluation.event_id == ev.id)))


@router.put("/events/{event_id}/evaluation", tags=["Laporan & Evaluasi"])
def save_evaluation(event_id: int, body: schemas.EvaluationIn, user: User = Depends(current_user), db=Depends(get_db)):
    ev = event_or_404(db, event_id)
    ensure_announced(ev)
    ensure_pic(ev, user)
    evl = db.scalar(select(EventEvaluation).where(EventEvaluation.event_id == ev.id))
    if evl is None:
        evl = EventEvaluation(event_id=ev.id, recorded_by=user.id)
        db.add(evl)
    evl.discussion_summary = body.ringkasan_diskusi.strip()
    evl.improvement_notes = body.catatan_perbaikan.strip()
    evl.meeting_date = body.tanggal_monthly_meeting
    evl.recorded_by = user.id
    evl.updated_at = now()
    db.commit()
    return evaluation_out(evl)


# ---------------------------------------------------------------- dashboard


@router.get("/dashboard", tags=["Dashboard"])
def dashboard(user: User = Depends(current_user), db=Depends(get_db)):
    roles = role_names(db)
    peran = roles.get(user.role_id)
    pending_approvals = []
    if peran == "Product Manager":
        rows = db.execute(
            select(Approval).where(Approval.status == "Menunggu Persetujuan").order_by(Approval.created_at.desc())
        ).scalars()
        pending_approvals = [approval_out(db, a, roles) for a in rows]

    approved = db.execute(
        select(Event).where(Event.status == "Disetujui", Event.stage != "PROPOSAL").order_by(Event.updated_at.desc())
    ).scalars().all()
    agenda = []
    for ev in approved:
        if peran == "Administrator":
            break
        d = event_brief(db, ev, roles)
        d["milik_saya"] = ev.pic_user_id == user.id
        agenda.append(d)
    agenda.sort(key=lambda x: (x["rencana_terbaru"] or {}).get("mulai") or "9999")

    aktivitas = []
    recent = db.execute(
        select(Approval).where(Approval.status != "Menunggu Persetujuan").order_by(Approval.decided_at.desc()).limit(6)
    ).scalars().all()
    for a in recent:
        ev = db.get(Event, a.event_id)
        if ev is None:
            continue
        decider = db.get(User, a.decided_by) if a.decided_by else None
        aktivitas.append({
            "teks": f"{decider.name if decider else 'Product Manager'} {'menyetujui' if a.status == 'Disetujui' else ('menolak' if a.status == 'Ditolak' else 'meminta revisi')} {'proposal' if a.stage == 'PROPOSAL' else 'rencana'} {ev.title}",
            "tone": {"Disetujui": "success", "Ditolak": "danger"}.get(a.status, "revision"),
            "waktu": iso(a.decided_at),
            "kegiatan_id": ev.id,
        })

    out = {"peran": peran, "pengguna": me_out(db, user), "aktivitas": aktivitas, "agenda": agenda, "antrean": pending_approvals}
    if peran == "Administrator":
        total = db.scalar(select(func.count(User.id))) or 0
        aktif = db.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0
        out["statistik"] = [
            {"label": "Total pengguna", "nilai": total, "catatan": f"{aktif} akun aktif"},
            {"label": "Administrator", "nilai": db.scalar(select(func.count(User.id)).where(User.role_id == role_id(db, "Administrator"))) or 0, "catatan": "Pengelola akun"},
            {"label": "Product Manager", "nilai": db.scalar(select(func.count(User.id)).where(User.role_id == role_id(db, "Product Manager"))) or 0, "catatan": "Peninjau proposal dan rencana"},
            {"label": "PIC", "nilai": db.scalar(select(func.count(User.id)).where(User.role_id == role_id(db, "PIC"))) or 0, "catatan": "Peran PIC juga dapat ditetapkan per kegiatan"},
        ]
        out["fokus"] = None
        out["proposal_saya"] = []
        return out

    if peran == "Product Manager":
        out["fokus"] = {
            "jenis": "persetujuan",
            "judul": f"{len(pending_approvals)} dokumen menunggu tinjauan Anda",
            "uraian": "Tinjau proposal kegiatan dan rencana akhir dari PIC sebelum tahap berikutnya.",
            "jumlah": len(pending_approvals),
        }
        out["statistik"] = [
            {"label": "Menunggu keputusan", "nilai": len(pending_approvals), "catatan": "Proposal dan rencana akhir"},
            {"label": "Disetujui", "nilai": db.scalar(select(func.count(Approval.id)).where(Approval.status == "Disetujui")) or 0, "catatan": "Total keputusan"},
            {"label": "Ditolak", "nilai": db.scalar(select(func.count(Approval.id)).where(Approval.status == "Ditolak")) or 0, "catatan": "Total keputusan"},
            {"label": "Perlu revisi", "nilai": db.scalar(select(func.count(Approval.id)).where(Approval.status == "Perlu Revisi")) or 0, "catatan": "Dikembalikan ke pengaju"},
        ]
        out["proposal_saya"] = []
        return out

    if peran == "PIC":
        my_events = [e for e in approved if e.pic_user_id == user.id]
        perlu_revisi = 0
        for ev in my_events:
            lp = latest_plan(db, ev.id)
            if lp is not None and lp.status == "Perlu Revisi":
                perlu_revisi += 1
        fokus = next((e for e in my_events if (latest_plan(db, e.id) and latest_plan(db, e.id).status in ("Perlu Revisi", "Draft"))), None)
        out["fokus"] = {
            "jenis": "rencana",
            "judul": f"{len(my_events)} kegiatan Anda pantau",
            "uraian": "Lengkapi rencana, pantau kehadiran, dan tutup laporan setelah kegiatan.",
            "jumlah": perlu_revisi,
            "kegiatan_id": fokus.id if fokus else None,
        } if my_events else None
        out["statistik"] = [
            {"label": "Kegiatan saya", "nilai": len(my_events), "catatan": "Sebagai PIC"},
            {"label": "Rencana perlu revisi", "nilai": perlu_revisi, "catatan": "Menunggu tindak lanjut"},
            {"label": "Sudah diumumkan", "nilai": sum(1 for e in my_events if e.announced_at), "catatan": "Pengumuman manual"},
            {"label": "Laporan final", "nilai": db.scalar(select(func.count(EventReport.id)).join(Event, Event.id == EventReport.event_id).where(Event.pic_user_id == user.id, EventReport.status == "Final")) or 0, "catatan": "Selesai"},
        ]
        out["proposal_saya"] = []
        return out

    # Employee
    my_proposals = db.execute(select(Event).where(Event.proposer_id == user.id).order_by(Event.updated_at.desc())).scalars().all()
    open_sel = db.execute(
        select(PicSelection, Event).join(Event, Event.id == PicSelection.event_id)
        .where(PicSelection.status == "DIBUKA", Event.stage == "PEMILIHAN_PIC")
        .order_by(PicSelection.id.desc())
    ).all()
    fokus = None
    for sel, ev in open_sel:
        voted = db.scalar(select(PicVote.id).where(PicVote.selection_id == sel.id, PicVote.voter_id == user.id))
        if sel.method == "VOTING" and not voted and not (sel.closes_at and now() > sel.closes_at):
            fokus = {
                "jenis": "voting",
                "judul": "Pemilihan PIC sedang berlangsung",
                "uraian": f"Pilih calon PIC untuk kegiatan {ev.title}. Satu suara per anggota, dapat diubah sebelum voting ditutup.",
                "kegiatan_id": ev.id,
                "batas_waktu": iso(sel.closes_at),
                "terisi": db.scalar(select(func.count(PicVote.id)).where(PicVote.selection_id == sel.id)) or 0,
                "total": db.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0,
            }
            break
    out["fokus"] = fokus
    out["statistik"] = [
        {"label": "Proposal saya", "nilai": len(my_proposals), "catatan": "Sepanjang waktu"},
        {"label": "Draft", "nilai": sum(1 for p in my_proposals if p.status == "Draft"), "catatan": "Belum diajukan"},
        {"label": "Disetujui", "nilai": sum(1 for p in my_proposals if p.status == "Disetujui"), "catatan": "Lanjut ke pemilihan PIC"},
        {"label": "Perlu revisi", "nilai": sum(1 for p in my_proposals if p.status == "Perlu Revisi"), "catatan": "Menunggu perbaikan"},
    ]
    out["proposal_saya"] = [event_brief(db, p, roles) for p in my_proposals[:5]]
    return out
