"""RFC 6238 TOTP MFA, Fernet secret encryption, recovery codes, and short-lived MFA challenge JWTs.

Uses strictly Python stdlib (`hmac`, `hashlib`, `base64`, `struct`, `secrets`) plus `cryptography`
(already pinned in `backend/requirements.txt`). Zero additional external dependencies required.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import quote
from uuid import uuid4

import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

PRIVILEGED_MFA_ROLES = frozenset({"COLLEGE_OWNER", "super_admin"})
TOTP_PERIOD_SECONDS = 30
TOTP_DIGITS = 6


def _fernet() -> Fernet:
    digest = hashlib.sha256(f"{settings.SECRET_KEY}:collegebites-mfa-v1".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def generate_totp_secret() -> str:
    """Generate a 160-bit Base32 TOTP secret (compatible with Google Authenticator, Authy, 1Password)."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def encrypt_mfa_secret(plain_secret: str) -> str:
    return _fernet().encrypt(plain_secret.strip().encode("utf-8")).decode("utf-8")


def decrypt_mfa_secret(encrypted_secret: str) -> str:
    try:
        return _fernet().decrypt(encrypted_secret.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt stored MFA secret") from exc


def build_otpauth_uri(secret: str, account_email: str, issuer: Optional[str] = None) -> str:
    iss = (issuer or settings.MFA_ISSUER or "CollegeBites").strip()
    label = quote(f"{iss}:{account_email}", safe=":")
    return (
        f"otpauth://totp/{label}"
        f"?secret={quote(secret)}"
        f"&issuer={quote(iss)}"
        f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD_SECONDS}"
    )


def _hotp(secret_b32: str, counter: int, digits: int = TOTP_DIGITS) -> str:
    padded = secret_b32.strip().upper().replace(" ", "")
    padding_needed = (-len(padded)) % 8
    key = base64.b32decode(padded + ("=" * padding_needed), casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**digits)
    return str(code_int).zfill(digits)


def current_totp_code(secret_b32: str, at_time: Optional[float] = None) -> str:
    ts = int(at_time if at_time is not None else time.time())
    return _hotp(secret_b32, ts // TOTP_PERIOD_SECONDS)


def verify_totp_code(secret_b32: str, code: str, *, valid_window: int = 1, at_time: Optional[float] = None) -> bool:
    clean = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(clean) != TOTP_DIGITS:
        return False
    ts = int(at_time if at_time is not None else time.time())
    base_counter = ts // TOTP_PERIOD_SECONDS
    matched = False
    for delta in range(-valid_window, valid_window + 1):
        expected = _hotp(secret_b32, base_counter + delta)
        if hmac.compare_digest(clean, expected):
            matched = True
    return matched


def hash_recovery_code(code: str) -> str:
    norm = "".join(ch for ch in (code or "").upper() if ch.isalnum())
    return hmac.new(settings.SECRET_KEY.encode("utf-8"), f"mfa_rec:{norm}".encode("utf-8"), hashlib.sha256).hexdigest()


def generate_recovery_codes(count: int = 8) -> tuple[List[str], List[str]]:
    """Generate single-use recovery codes (plaintext returned once, SHA-256 HMAC hashes persisted)."""
    plain_codes: List[str] = []
    hashes: List[str] = []
    for _ in range(count):
        raw = secrets.token_hex(4).upper()
        formatted = f"{raw[:4]}-{raw[4:]}"
        plain_codes.append(formatted)
        hashes.append(hash_recovery_code(formatted))
    return plain_codes, hashes


def consume_recovery_code(stored_hashes: Optional[List[str]], presented_code: str) -> tuple[bool, List[str]]:
    """Match and remove one recovery code in constant-time scan."""
    if not stored_hashes or not presented_code:
        return False, list(stored_hashes or [])
    candidate = hash_recovery_code(presented_code)
    matched_idx = -1
    for i, h in enumerate(stored_hashes):
        if hmac.compare_digest(str(h), candidate):
            matched_idx = i
    if matched_idx < 0:
        return False, list(stored_hashes)
    remaining = [h for i, h in enumerate(stored_hashes) if i != matched_idx]
    return True, remaining


def create_mfa_challenge_token(
    *,
    user_id: str,
    purpose: str,  # verify | enroll
    portal: Optional[str] = None,
    token_scope: Optional[str] = None,
    device_info: Optional[str] = None,
) -> str:
    now = datetime.now(timezone.utc)
    ttl = max(2, int(settings.MFA_CHALLENGE_EXPIRE_MINUTES or 5))
    payload: Dict[str, Any] = {
        "sub": user_id,
        "type": "mfa_challenge",
        "purpose": purpose,
        "jti": str(uuid4()),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl)).timestamp()),
    }
    if portal:
        payload["portal"] = portal
    if token_scope:
        payload["scope"] = token_scope
    if device_info:
        payload["dev"] = device_info[:180]
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_mfa_challenge_token(token: str) -> Dict[str, Any]:
    payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    if payload.get("type") != "mfa_challenge":
        raise jwt.InvalidTokenError("Invalid MFA challenge token type")
    return payload
