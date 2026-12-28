import os
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from .db import get_db
from .models import Role, User

JWT_SECRET = os.getenv("JWT_SECRET", "gatherly-dev-secret-change-me")
JWT_ALGO = "HS256"
JWT_EXPIRE_HOURS = int(os.getenv("JWT_EXPIRE_HOURS", "12"))
bearer = HTTPBearer(auto_error=False)


def hash_password(raw: str) -> str:
    return bcrypt.hashpw(raw.encode(), bcrypt.gensalt()).decode()


def verify_password(raw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(raw.encode(), hashed.encode())
    except ValueError:
        return False


def make_token(user_id: int) -> str:
    payload = {
        "sub": str(user_id),
        "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRE_HOURS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGO)


def current_user(
    cred: HTTPAuthorizationCredentials | None = Depends(bearer),
    db=Depends(get_db),
) -> User:
    if cred is None:
        raise HTTPException(401, "Sesi tidak ditemukan. Silakan masuk kembali.")
    try:
        payload = jwt.decode(cred.credentials, JWT_SECRET, algorithms=[JWT_ALGO])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(401, "Sesi tidak valid atau sudah berakhir.")
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(401, "Akun tidak aktif.")
    return user


def role_of(db, user: User) -> str:
    return db.get(Role, user.role_id).name


def is_pm(db, user: User) -> bool:
    return role_of(db, user) == "Product Manager"


def is_admin(db, user: User) -> bool:
    return role_of(db, user) == "Administrator"


def require_pm(user: User = Depends(current_user), db=Depends(get_db)) -> User:
    if not is_pm(db, user):
        raise HTTPException(403, "Hanya Product Manager yang dapat melakukan aksi ini.")
    return user


def require_admin(user: User = Depends(current_user), db=Depends(get_db)) -> User:
    if not is_admin(db, user):
        raise HTTPException(403, "Hanya Administrator yang dapat mengelola pengguna.")
    return user


def active_users(db, exclude_admin: bool = False) -> list[User]:
    rows = db.execute(select(User).where(User.is_active.is_(True)).order_by(User.name)).scalars().all()
    if not exclude_admin:
        return rows
    admin_ids = set(db.execute(select(User.id).where(User.role_id.in_(select(Role.id).where(Role.name == "Administrator")))).scalars())
    return [u for u in rows if u.id not in admin_ids]
