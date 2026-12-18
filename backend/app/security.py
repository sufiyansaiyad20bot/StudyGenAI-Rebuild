import base64
import hashlib
import hmac
import os
import re
from datetime import datetime, timedelta, timezone

import jwt

from .config import settings
from .errors import AppError

ITERATIONS = 310_000
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${_b64(salt)}${_b64(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt, dk = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        test = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), base64.b64decode(salt), int(iters)
        )
        return hmac.compare_digest(test, base64.b64decode(dk))
    except Exception:
        return False


def create_token(user_id: int) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(hours=settings.TOKEN_HOURS),
    }
    return jwt.encode(payload, settings.secret_key(), algorithm="HS256")


def decode_token(token: str) -> int:
    try:
        data = jwt.decode(token, settings.secret_key(), algorithms=["HS256"])
        return int(data["sub"])
    except Exception:
        raise AppError(401, "Your session has expired. Please sign in again.", "session_expired")
