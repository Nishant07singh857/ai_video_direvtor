from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

import jwt
from passlib.context import CryptContext

from app.core.config import settings

logger = logging.getLogger(__name__)
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Process-local fallback revocation map (jti -> expiry epoch seconds) when Redis is absent in tests/local dev
_LOCAL_REVOKED_JTIS: dict[str, float] = {}
_REDIS_BACKOFF_UNTIL: float = 0.0


def _should_skip_redis_now(now_mono: float) -> bool:
    return (
        settings.ENVIRONMENT.strip().lower() != "production"
        and now_mono < _REDIS_BACKOFF_UNTIL
    )


def get_password_hash(password: str) -> str:
    password_bytes = password.encode("utf-8")[:72]
    return pwd_context.hash(password_bytes.decode("utf-8", "ignore"))


def verify_password(plain_password: str, hashed_password: str) -> bool:
    password_bytes = plain_password.encode("utf-8")[:72]
    return pwd_context.verify(password_bytes.decode("utf-8", "ignore"), hashed_password)


# Precomputed bcrypt hash (rounds=12, same cost as real hashes) of a throwaway
# string. Login verifies against this when the account does not exist so the
# response time does not reveal whether an email is registered.
DUMMY_PASSWORD_HASH = "$2b$12$i3yM8T/QCR8cmPeLUgtSneY.Zxj4wxPepgrGprB9k/XXN2sRN/zgK"


async def get_password_hash_async(password: str) -> str:
    """bcrypt hash off the event loop (~1s CPU must never block the loop)."""
    return await asyncio.to_thread(get_password_hash, password)


async def verify_password_async(plain_password: str, hashed_password: str) -> bool:
    """bcrypt verify off the event loop (~1s CPU must never block the loop)."""
    return await asyncio.to_thread(verify_password, plain_password, hashed_password)


def create_access_token(subject: str | Any, expires_delta: Optional[timedelta] = None) -> str:
    if expires_delta:
        expire = datetime.now(UTC) + expires_delta
    else:
        expire = datetime.now(UTC) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode = {
        "exp": expire,
        "sub": str(subject),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def verify_token(token: str) -> Optional[dict[str, Any]]:
    """Verify a JWT access token signature & expiry and return its payload."""
    try:
        # PyJWT (replaced python-jose 2026-12-23: jose pulled the
        # unmaintained ecdsa/pyasn1 chain with no fixes). HS* tokens are
        # plain JWS, so tokens issued before the migration still verify.
        # algorithms= is an allowlist: alg=none / RS256 confusion rejected.
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except jwt.PyJWTError:
        return None


def decode_access_token(token: str) -> Optional[str]:
    payload = verify_token(token)
    if payload:
        return payload.get("sub")
    return None


def _prune_local_denylist(now: float) -> None:
    expired = [k for k, exp_ts in _LOCAL_REVOKED_JTIS.items() if exp_ts <= now]
    for k in expired:
        _LOCAL_REVOKED_JTIS.pop(k, None)


async def revoke_jti(jti: str, ttl_seconds: int = 1800) -> None:
    """Persist token JTI in Redis denylist (and process-local fallback)."""
    global _REDIS_BACKOFF_UNTIL
    if not jti:
        return
    ttl = max(1, int(ttl_seconds))
    now = time.time()
    _prune_local_denylist(now)
    _LOCAL_REVOKED_JTIS[jti] = now + ttl
    now_mono = time.monotonic()
    if _should_skip_redis_now(now_mono):
        return
    try:
        from app.core.redis import get_redis

        client = await get_redis()
        await client.setex(f"revoked:jti:{jti}", ttl, "1")
    except Exception as exc:
        if settings.ENVIRONMENT.strip().lower() != "production":
            _REDIS_BACKOFF_UNTIL = now_mono + 30.0
        logger.debug("Redis JTI revocation unavailable; using local denylist only: %s", exc)


async def revoke_token(token: Optional[str]) -> None:
    if not token:
        return
    payload = verify_token(token)
    if not payload:
        return
    jti = payload.get("jti")
    if not jti:
        return
    exp = payload.get("exp")
    ttl = int(max(1, float(exp) - time.time())) if exp else settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    await revoke_jti(str(jti), ttl_seconds=ttl)


async def is_jti_revoked(jti: Optional[str]) -> bool:
    global _REDIS_BACKOFF_UNTIL
    if not jti:
        return True
    now = time.time()
    _prune_local_denylist(now)
    if jti in _LOCAL_REVOKED_JTIS:
        return True
    now_mono = time.monotonic()
    if _should_skip_redis_now(now_mono):
        return False
    try:
        from app.core.redis import get_redis

        client = await get_redis()
        return bool(await client.exists(f"revoked:jti:{jti}"))
    except Exception:
        if settings.ENVIRONMENT.strip().lower() != "production":
            _REDIS_BACKOFF_UNTIL = now_mono + 30.0
        return False
