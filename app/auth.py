import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt

from app.config import get_settings


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120_000).hex()
    return f"{salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt, expected_digest = stored_hash.split("$", 1)
    except ValueError:
        return False
    actual_digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120_000).hex()
    return hmac.compare_digest(actual_digest, expected_digest)


def create_access_token(username: str, role: str) -> str:
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=get_settings().access_token_minutes)
    return jwt.encode({"sub": username, "role": role, "iat": now, "exp": expires}, get_settings().jwt_secret, algorithm="HS256")


def decode_access_token(token: str) -> dict[str, str]:
    try:
        payload = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
    except JWTError as error:
        raise ValueError("Invalid or expired access token") from error
    if not payload.get("sub") or not payload.get("role"):
        raise ValueError("Access token is missing required claims")
    return {"username": str(payload["sub"]), "role": str(payload["role"])}
