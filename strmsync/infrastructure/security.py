"""Optional single-admin session authentication for the web dashboard and API."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

SESSION_COOKIE_NAME = "strmsync_session"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_KEY_LENGTH = 32
_MAX_SCRYPT_N = 1 << 20
_TEMP_PASSWORD_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"


def generate_temporary_password() -> str:
    """Generate a high-entropy, visually unambiguous temporary password."""
    groups = [
        "".join(secrets.choice(_TEMP_PASSWORD_ALPHABET) for _ in range(4))
        for _ in range(4)
    ]
    return "-".join(groups)


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def hash_password(password: str) -> str:
    """Hash a plaintext password using stdlib scrypt into a portable PHC-like string."""
    if not password:
        raise ValueError("password must not be empty")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_KEY_LENGTH,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64encode(salt)}${_b64encode(derived)}"


def is_valid_password_hash(encoded: str) -> bool:
    """Return whether ``encoded`` uses a supported and well-formed hash format."""
    parts = encoded.split("$")
    try:
        if len(parts) == 6 and parts[0] == "scrypt":
            n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
            if n < 2 or (n & (n - 1)) != 0 or n > _MAX_SCRYPT_N or r < 1 or p < 1:
                return False
            salt = _b64decode(parts[4])
            digest = _b64decode(parts[5])
            return len(salt) >= 8 and len(digest) >= 16
        if len(parts) == 4 and parts[0] == "pbkdf2_sha256":
            iterations = int(parts[1])
            if iterations < 100_000:
                return False
            salt = _b64decode(parts[2])
            digest = _b64decode(parts[3])
            return len(salt) >= 8 and len(digest) >= 16
    except (ValueError, UnicodeEncodeError):
        return False
    return False


def verify_password(password: str, encoded: str) -> bool:
    """Verify ``password`` against a stored hash in constant time."""
    if not password or not is_valid_password_hash(encoded):
        return False
    parts = encoded.split("$")
    try:
        if parts[0] == "scrypt":
            n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
            salt = _b64decode(parts[4])
            expected = _b64decode(parts[5])
            actual = hashlib.scrypt(
                password.encode("utf-8"),
                salt=salt,
                n=n,
                r=r,
                p=p,
                dklen=len(expected),
            )
            return hmac.compare_digest(actual, expected)
        if parts[0] == "pbkdf2_sha256":
            iterations = int(parts[1])
            salt = _b64decode(parts[2])
            expected = _b64decode(parts[3])
            actual = hashlib.pbkdf2_hmac(
                "sha256",
                password.encode("utf-8"),
                salt,
                iterations,
                dklen=len(expected),
            )
            return hmac.compare_digest(actual, expected)
    except (ValueError, MemoryError):
        return False
    return False


def safe_next_path(raw: str | None, default: str = "/") -> str:
    """Restrict post-login redirects to same-origin relative paths."""
    if not raw:
        return default
    candidate = raw.strip()
    if not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return default
    parsed = urlsplit(candidate)
    if parsed.scheme or parsed.netloc:
        return default
    if parsed.path in {"/login", "/logout"}:
        return default
    return candidate


@dataclass(slots=True)
class LoginRateLimiter:
    """Sliding-window brute-force limiter keyed by client identifier."""

    max_attempts: int = 5
    window_seconds: int = 300
    monotonic: Callable[[], float] = time.monotonic
    _failures: dict[str, deque[float]] = field(default_factory=dict, init=False, repr=False)

    def _prune(self, key: str, now: float) -> deque[float]:
        bucket = self._failures.get(key)
        if bucket is None:
            return deque()
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            self._failures.pop(key, None)
        return bucket

    def retry_after(self, key: str) -> int:
        """Return remaining lockout seconds for ``key``, or 0 if allowed."""
        now = self.monotonic()
        bucket = self._prune(key, now)
        if len(bucket) < self.max_attempts:
            return 0
        remaining = int(self.window_seconds - (now - bucket[0])) + 1
        return max(1, remaining)

    def record_failure(self, key: str) -> None:
        now = self.monotonic()
        bucket = self._prune(key, now)
        bucket.append(now)
        self._failures[key] = bucket

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


class SessionAuthManager:
    """Issue and verify HMAC-signed stateless session tokens for one admin account."""

    def __init__(
        self,
        *,
        username: str,
        password_hash: str,
        session_secret: str | None = None,
        session_ttl_seconds: int = 604800,
        cookie_secure: bool = False,
        must_change_password: bool = False,
        mutable: bool = False,
        wall_clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if session_ttl_seconds < 60:
            raise ValueError("session_ttl_seconds must be at least 60")
        self.session_ttl_seconds = session_ttl_seconds
        self.cookie_secure = cookie_secure
        self.mutable = mutable
        self._wall_clock = wall_clock
        self._default_secret = (
            session_secret.encode("utf-8") if session_secret else secrets.token_bytes(32)
        )
        self.username = ""
        self._password_hash = ""
        self.must_change_password = False
        self._signing_key = b""
        self.update_credentials(
            username=username,
            password_hash=password_hash,
            session_secret=session_secret,
            must_change_password=must_change_password,
        )
        self.rate_limiter = LoginRateLimiter(monotonic=monotonic)

    def update_credentials(
        self,
        *,
        username: str,
        password_hash: str,
        session_secret: str | None = None,
        must_change_password: bool = False,
    ) -> None:
        if not username.strip():
            raise ValueError("auth username must not be empty")
        if not is_valid_password_hash(password_hash):
            raise ValueError("auth password_hash is invalid")
        self.username = username.strip()
        self._password_hash = password_hash
        self.must_change_password = must_change_password
        raw_secret = (
            session_secret.encode("utf-8") if session_secret else self._default_secret
        )
        # Bind signing key to the active password hash so password changes invalidate
        # all previously issued sessions automatically.
        self._signing_key = hashlib.sha256(
            raw_secret + b"\x00" + password_hash.encode("utf-8")
        ).digest()

    def verify_credentials(self, username: str, password: str) -> bool:
        user_ok = hmac.compare_digest(username.encode("utf-8"), self.username.encode("utf-8"))
        # Always run password verification so timing does not leak username validity.
        password_ok = verify_password(password, self._password_hash)
        return user_ok and password_ok

    def create_token(self) -> str:
        expires_at = int(self._wall_clock()) + self.session_ttl_seconds
        payload = json.dumps(
            {"u": self.username, "exp": expires_at},
            separators=(",", ":"),
        ).encode("utf-8")
        encoded = _b64encode(payload)
        signature = hmac.digest(self._signing_key, encoded.encode("ascii"), "sha256").hex()
        return f"{encoded}.{signature}"

    def authenticate(self, token: str | None) -> str | None:
        if not token or "." not in token:
            return None
        encoded, provided_sig = token.rsplit(".", 1)
        expected_sig = hmac.digest(self._signing_key, encoded.encode("ascii"), "sha256").hex()
        if not hmac.compare_digest(provided_sig.encode("ascii"), expected_sig.encode("ascii")):
            return None
        try:
            data = json.loads(_b64decode(encoded).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        user = data.get("u")
        expires_at = data.get("exp")
        if not isinstance(user, str) or not isinstance(expires_at, int):
            return None
        if expires_at <= int(self._wall_clock()):
            return None
        if not hmac.compare_digest(user.encode("utf-8"), self.username.encode("utf-8")):
            return None
        return user
