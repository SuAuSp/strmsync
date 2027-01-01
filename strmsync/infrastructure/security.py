"""Optional single-admin session authentication for the web dashboard and API."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections import deque
from collections.abc import Callable, Mapping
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


def _normalize_host(host: str, *, scheme: str = "") -> str:
    cleaned = host.strip().lower()
    if scheme == "https" and cleaned.endswith(":443"):
        return cleaned[:-4]
    if scheme == "http" and cleaned.endswith(":80"):
        return cleaned[:-3]
    return cleaned


def is_same_origin_request(
    headers: Mapping[str, str],
    request_host: str | None,
) -> bool:
    """Validate Fetch Metadata and Origin/Referer headers for state-changing requests.

    Browser-initiated cross-site and sibling-subdomain (``same-site``) requests always
    send ``Sec-Fetch-Site`` and/or ``Origin`` and are rejected when they do not strictly
    match the current origin. Non-browser API clients that omit all three headers are
    still permitted.
    """
    fetch_site = (headers.get("sec-fetch-site") or "").strip().lower()
    if fetch_site and fetch_site not in {"same-origin", "none"}:
        return False

    origin = (headers.get("origin") or "").strip()
    referer = (headers.get("referer") or "").strip()
    if not origin and not referer:
        return True

    expected_host = (request_host or "").strip().lower()
    if not expected_host:
        return False

    if origin:
        if origin.lower() == "null":
            return False
        parsed = urlsplit(origin)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        return _normalize_host(parsed.netloc, scheme=parsed.scheme) == _normalize_host(
            expected_host, scheme=parsed.scheme
        )

    parsed_ref = urlsplit(referer)
    if parsed_ref.scheme not in {"http", "https"} or not parsed_ref.netloc:
        return False
    return _normalize_host(parsed_ref.netloc, scheme=parsed_ref.scheme) == _normalize_host(
        expected_host, scheme=parsed_ref.scheme
    )


@dataclass(slots=True)
class LoginRateLimiter:
    """Bounded sliding-window brute-force limiter with per-client and global caps."""

    max_attempts: int = 5
    window_seconds: int = 300
    monotonic: Callable[[], float] = time.monotonic
    max_tracked_keys: int = 1024
    global_max_attempts: int = 30
    global_window_seconds: int = 300
    _failures: dict[str, deque[float]] = field(default_factory=dict, init=False, repr=False)
    _global_failures: deque[float] = field(default_factory=deque, init=False, repr=False)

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

    def _prune_global(self, now: float) -> None:
        cutoff = now - self.global_window_seconds
        while self._global_failures and self._global_failures[0] <= cutoff:
            self._global_failures.popleft()

    def _enforce_capacity(self, now: float) -> None:
        if len(self._failures) < self.max_tracked_keys:
            return
        cutoff = now - self.window_seconds
        expired = [
            k for k, bucket in self._failures.items() if not bucket or bucket[-1] <= cutoff
        ]
        for k in expired:
            self._failures.pop(k, None)
        while len(self._failures) >= self.max_tracked_keys:
            oldest_key = next(iter(self._failures))
            self._failures.pop(oldest_key, None)

    def retry_after(self, key: str) -> int:
        """Return remaining lockout seconds for ``key`` or global cap, or 0 if allowed."""
        now = self.monotonic()
        self._prune_global(now)
        global_remaining = 0
        if len(self._global_failures) >= self.global_max_attempts:
            global_remaining = max(
                1, int(self.global_window_seconds - (now - self._global_failures[0])) + 1
            )
        bucket = self._prune(key, now)
        key_remaining = 0
        if len(bucket) >= self.max_attempts:
            key_remaining = max(1, int(self.window_seconds - (now - bucket[0])) + 1)
        return max(key_remaining, global_remaining)

    def record_failure(self, key: str) -> None:
        now = self.monotonic()
        self._prune_global(now)
        self._global_failures.append(now)
        bucket = self._prune(key, now)
        if key not in self._failures:
            self._enforce_capacity(now)
        else:
            # Refresh insertion order so recently active keys are not evicted first.
            self._failures.pop(key, None)
        bucket.append(now)
        self._failures[key] = bucket

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


class SessionAuthManager:
    """Issue and verify HMAC-signed stateless session tokens for one admin account."""

    _MAX_REVOKED_TOKENS = 512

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
        self._revoked_tokens: dict[str, int] = {}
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
        self._revoked_tokens.clear()

    def _prune_revoked(self, now: int) -> None:
        expired = [digest for digest, exp in self._revoked_tokens.items() if exp <= now]
        for digest in expired:
            self._revoked_tokens.pop(digest, None)

    def revoke_token(self, token: str | None) -> None:
        """Immediately revoke a single session token until its natural expiration."""
        if not token or "." not in token:
            return
        now = int(self._wall_clock())
        self._prune_revoked(now)
        encoded, _ = token.rsplit(".", 1)
        expires_at = now + self.session_ttl_seconds
        try:
            data = json.loads(_b64decode(encoded).decode("utf-8"))
            if isinstance(data, dict) and isinstance(data.get("exp"), int):
                expires_at = data["exp"]
        except (ValueError, UnicodeDecodeError):
            pass
        if expires_at <= now:
            return
        if len(self._revoked_tokens) >= self._MAX_REVOKED_TOKENS:
            oldest = next(iter(self._revoked_tokens))
            self._revoked_tokens.pop(oldest, None)
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        self._revoked_tokens[digest] = expires_at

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
        now = int(self._wall_clock())
        self._prune_revoked(now)
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        if digest in self._revoked_tokens:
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
        if expires_at <= now:
            return None
        if not hmac.compare_digest(user.encode("utf-8"), self.username.encode("utf-8")):
            return None
        return user
