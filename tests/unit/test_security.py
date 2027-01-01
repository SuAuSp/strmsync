"""Unit tests for password hashing, session signing, rate limiting, and auth config."""

from __future__ import annotations

import base64
import hashlib
import io
from pathlib import Path

import pytest

from strmsync.application import AuthService
from strmsync.application.exceptions import PasswordChangeError
from strmsync.cli import main as cli_main
from strmsync.infrastructure.config import ConfigurationFileError, load_settings_file
from strmsync.infrastructure.security import (
    LoginRateLimiter,
    SessionAuthManager,
    generate_temporary_password,
    hash_password,
    is_same_origin_request,
    is_valid_password_hash,
    safe_next_path,
    verify_password,
)
from tests.unit.application.fakes import FakeStore, FakeUnitOfWorkFactory


def test_scrypt_and_pbkdf2_password_hashing() -> None:
    encoded = hash_password("s3cret-pass!")
    assert encoded.startswith("scrypt$")
    assert is_valid_password_hash(encoded)
    assert verify_password("s3cret-pass!", encoded) is True
    assert verify_password("wrong-pass", encoded) is False
    assert verify_password("", encoded) is False

    def _b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")

    salt = b"1234567890abcdef"
    dk = hashlib.pbkdf2_hmac("sha256", b"legacy-pw", salt, 120_000, dklen=32)
    pbkdf2_hash = f"pbkdf2_sha256$120000${_b64(salt)}${_b64(dk)}"
    assert is_valid_password_hash(pbkdf2_hash)
    assert verify_password("legacy-pw", pbkdf2_hash) is True
    assert verify_password("nope", pbkdf2_hash) is False

    assert is_valid_password_hash("plaintext") is False
    assert is_valid_password_hash("scrypt$notanint$8$1$aaaa$bbbb") is False


def test_session_tokens_expire_and_invalidate_on_password_change() -> None:
    now = [1_000_000.0]
    pw_hash = hash_password("pass-one")
    manager = SessionAuthManager(
        username="admin",
        password_hash=pw_hash,
        session_secret="fixed-secret",
        session_ttl_seconds=120,
        wall_clock=lambda: now[0],
    )
    token = manager.create_token()
    assert manager.authenticate(token) == "admin"
    assert manager.authenticate(token + "x") is None
    assert manager.authenticate("malformed") is None

    now[0] += 121
    assert manager.authenticate(token) is None

    # Rotating password invalidates previously valid tokens even with the same session secret.
    now[0] = 1_000_010.0
    rotated = SessionAuthManager(
        username="admin",
        password_hash=hash_password("pass-two"),
        session_secret="fixed-secret",
        session_ttl_seconds=120,
        wall_clock=lambda: now[0],
    )
    assert rotated.authenticate(token) is None


def test_login_rate_limiter_locks_and_recovers() -> None:
    clock = [100.0]
    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60, monotonic=lambda: clock[0])
    assert limiter.retry_after("127.0.0.1") == 0
    for _ in range(3):
        limiter.record_failure("127.0.0.1")
    assert limiter.retry_after("127.0.0.1") > 0
    assert limiter.retry_after("10.0.0.2") == 0

    clock[0] += 61.0
    assert limiter.retry_after("127.0.0.1") == 0

    limiter.record_failure("127.0.0.1")
    limiter.reset("127.0.0.1")
    assert limiter.retry_after("127.0.0.1") == 0


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, "/"),
        ("", "/"),
        ("/tasks/3", "/tasks/3"),
        ("/tasks/3?tab=logs", "/tasks/3?tab=logs"),
        ("//evil.example/phish", "/"),
        ("https://evil.example/phish", "/"),
        ("/\\evil.example", "/"),
        ("/login", "/"),
        ("/logout", "/"),
    ],
)
def test_safe_next_path_rejects_open_redirects(raw: str | None, expected: str) -> None:
    assert safe_next_path(raw) == expected


def test_settings_load_auth_from_yaml_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pw_hash = hash_password("my-pass")
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    settings_file = tmp_path / "settings.yaml"
    settings_file.write_text(
        f"database_path: ./db.sqlite3\n"
        f"allowed_source_roots:\n  - {src}\n"
        f"allowed_destination_roots:\n  - {dst}\n",
        encoding="utf-8",
    )

    unprotected = load_settings_file(settings_file)
    assert unprotected.auth is None

    monkeypatch.setenv("STRMSYNC_AUTH_USERNAME", "ops")
    monkeypatch.setenv("STRMSYNC_AUTH_PASSWORD_HASH", pw_hash)
    monkeypatch.setenv("STRMSYNC_AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("STRMSYNC_AUTH_SESSION_TTL", "3600")
    protected = load_settings_file(settings_file)
    assert protected.auth is not None
    assert protected.auth.username == "ops"
    assert protected.auth.password_hash == pw_hash
    assert protected.auth.cookie_secure is True
    assert protected.auth.session_ttl_seconds == 3600

    monkeypatch.setenv("STRMSYNC_AUTH_PASSWORD_HASH", "not-a-valid-hash")
    with pytest.raises(ConfigurationFileError, match="password_hash"):
        load_settings_file(settings_file)


def test_cli_auth_hash_password_stdin(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("cli-secret-123\n"))
    exit_code = cli_main(["auth", "hash-password", "--stdin"])
    assert exit_code == 0
    generated = capsys.readouterr().out.strip()
    assert verify_password("cli-secret-123", generated) is True


def test_auth_service_first_run_bootstrap_and_password_change() -> None:
    store = FakeStore()
    service = AuthService(FakeUnitOfWorkFactory(store))

    first = service.ensure_admin()
    assert first.account.username == "admin"
    assert first.account.must_change_password is True
    assert first.generated_password is not None
    assert len(first.generated_password.split("-")) == 4
    assert verify_password(first.generated_password, first.account.password_hash)

    second = service.ensure_admin()
    assert second.generated_password is None
    assert second.account.password_hash == first.account.password_hash

    with pytest.raises(PasswordChangeError, match="当前密码不正确"):
        service.change_password(
            current_password="wrong",
            new_password="new-password-123",
            confirm_password="new-password-123",
        )
    with pytest.raises(PasswordChangeError, match="至少需要 8 位"):
        service.change_password(
            current_password=first.generated_password,
            new_password="short",
            confirm_password="short",
        )
    with pytest.raises(PasswordChangeError, match="不一致"):
        service.change_password(
            current_password=first.generated_password,
            new_password="new-password-123",
            confirm_password="different-password",
        )
    with pytest.raises(PasswordChangeError, match="不能与当前密码相同"):
        service.change_password(
            current_password=first.generated_password,
            new_password=first.generated_password,
            confirm_password=first.generated_password,
        )

    updated = service.change_password(
        current_password=first.generated_password,
        new_password="my-strong-password",
        confirm_password="my-strong-password",
        new_username="owner",
    )
    assert updated.username == "owner"
    assert updated.must_change_password is False
    assert updated.session_secret != first.account.session_secret
    assert verify_password("my-strong-password", updated.password_hash)

    temp_pw = generate_temporary_password()
    assert len(temp_pw) == 19


def test_cli_reset_password_and_enabled_mode_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    settings_file = tmp_path / "settings.yaml"
    settings_file.write_text(
        f"database_path: ./db.sqlite3\n"
        f"allowed_source_roots:\n  - {src}\n"
        f"allowed_destination_roots:\n  - {dst}\n"
        f"auth:\n  enabled: true\n",
        encoding="utf-8",
    )
    loaded = load_settings_file(settings_file)
    assert loaded.auth is not None
    assert loaded.auth.username == "admin"
    assert loaded.auth.password_hash is None

    exit_code = cli_main(
        ["auth", "reset-password", "--settings", str(settings_file), "--random"]
    )
    assert exit_code == 0
    output = capsys.readouterr().out
    assert "temporary password:" in output


def test_rate_limiter_enforces_global_cap_and_bounded_memory() -> None:
    clock = [100.0]
    limiter = LoginRateLimiter(
        max_attempts=5,
        window_seconds=60,
        monotonic=lambda: clock[0],
        max_tracked_keys=10,
        global_max_attempts=12,
        global_window_seconds=60,
    )
    for i in range(12):
        limiter.record_failure(f"198.51.100.{i}")
    assert len(limiter._failures) <= 10
    # Even a brand new client key is locked once global cap is reached.
    assert limiter.retry_after("203.0.113.99") > 0

    clock[0] += 61.0
    assert limiter.retry_after("203.0.113.99") == 0


def test_session_token_revocation_invalidates_logged_out_token() -> None:
    now = [1_000_000.0]
    manager = SessionAuthManager(
        username="admin",
        password_hash=hash_password("pass-one"),
        session_secret="fixed-secret",
        session_ttl_seconds=600,
        wall_clock=lambda: now[0],
    )
    token = manager.create_token()
    assert manager.authenticate(token) == "admin"
    manager.revoke_token(token)
    assert manager.authenticate(token) is None


@pytest.mark.parametrize(
    ("headers", "host", "expected"),
    [
        ({}, "strmsync.example.com", True),
        (
            {"origin": "https://strmsync.example.com", "sec-fetch-site": "same-origin"},
            "strmsync.example.com",
            True,
        ),
        (
            {"origin": "https://strmsync.example.com:443"},
            "strmsync.example.com",
            True,
        ),
        (
            {"sec-fetch-site": "cross-site", "origin": "https://evil.example"},
            "strmsync.example.com",
            False,
        ),
        (
            {"sec-fetch-site": "same-site", "origin": "https://other.example.com"},
            "strmsync.example.com",
            False,
        ),
        ({"origin": "null"}, "strmsync.example.com", False),
        ({"referer": "https://evil.example/form"}, "strmsync.example.com", False),
        ({"referer": "https://strmsync.example.com/tasks/1"}, "strmsync.example.com", True),
    ],
)
def test_is_same_origin_request_blocks_csrf_and_subdomain_attacks(
    headers: dict[str, str], host: str, expected: bool
) -> None:
    assert is_same_origin_request(headers, host) is expected
