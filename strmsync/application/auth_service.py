"""Application use cases for first-run admin bootstrap and password management."""

import secrets

from strmsync.application.exceptions import PasswordChangeError
from strmsync.application.models import AdminAccount, BootstrapAdminResult
from strmsync.application.ports import UnitOfWorkFactory
from strmsync.infrastructure.security import (
    generate_temporary_password,
    hash_password,
    verify_password,
)

MIN_PASSWORD_LENGTH = 8


class AuthService:
    def __init__(self, unit_of_work_factory: UnitOfWorkFactory) -> None:
        self._unit_of_work_factory = unit_of_work_factory

    def get_admin(self) -> AdminAccount | None:
        with self._unit_of_work_factory() as unit_of_work:
            return unit_of_work.admin_accounts.get()

    def ensure_admin(self, *, default_username: str = "admin") -> BootstrapAdminResult:
        cleaned = default_username.strip() or "admin"
        with self._unit_of_work_factory() as unit_of_work:
            existing = unit_of_work.admin_accounts.get()
            if existing is not None:
                return BootstrapAdminResult(account=existing, generated_password=None)
            temporary_password = generate_temporary_password()
            account = unit_of_work.admin_accounts.save(
                username=cleaned,
                password_hash=hash_password(temporary_password),
                session_secret=secrets.token_hex(32),
                must_change_password=True,
            )
            unit_of_work.commit()
            return BootstrapAdminResult(
                account=account,
                generated_password=temporary_password,
            )

    def change_password(
        self,
        *,
        current_password: str,
        new_password: str,
        confirm_password: str,
        new_username: str | None = None,
    ) -> AdminAccount:
        with self._unit_of_work_factory() as unit_of_work:
            existing = unit_of_work.admin_accounts.get()
            if existing is None:
                raise PasswordChangeError("管理员账号尚未初始化。")
            if not verify_password(current_password, existing.password_hash):
                raise PasswordChangeError("当前密码不正确。")
            if len(new_password) < MIN_PASSWORD_LENGTH:
                raise PasswordChangeError(f"新密码长度至少需要 {MIN_PASSWORD_LENGTH} 位。")
            if new_password != confirm_password:
                raise PasswordChangeError("两次输入的新密码不一致。")
            if new_password == current_password:
                raise PasswordChangeError("新密码不能与当前密码相同。")
            target_username = existing.username
            if new_username is not None:
                cleaned = new_username.strip()
                if not cleaned:
                    raise PasswordChangeError("用户名不能为空。")
                target_username = cleaned
            updated = unit_of_work.admin_accounts.save(
                username=target_username,
                password_hash=hash_password(new_password),
                session_secret=secrets.token_hex(32),
                must_change_password=False,
            )
            unit_of_work.commit()
            return updated

    def reset_password(
        self,
        *,
        new_password: str | None = None,
        username: str | None = None,
    ) -> tuple[AdminAccount, str]:
        with self._unit_of_work_factory() as unit_of_work:
            existing = unit_of_work.admin_accounts.get()
            target_username = (
                username.strip()
                if username is not None and username.strip()
                else (existing.username if existing is not None else "admin")
            )
            if new_password is None:
                password = generate_temporary_password()
                must_change = True
            else:
                if len(new_password) < MIN_PASSWORD_LENGTH:
                    raise PasswordChangeError(
                        f"新密码长度至少需要 {MIN_PASSWORD_LENGTH} 位。"
                    )
                password = new_password
                must_change = False
            updated = unit_of_work.admin_accounts.save(
                username=target_username,
                password_hash=hash_password(password),
                session_secret=secrets.token_hex(32),
                must_change_password=must_change,
            )
            unit_of_work.commit()
            return updated, password

    def rotate_session_secret(self) -> AdminAccount | None:
        """Rotate the stored session secret so all previously issued tokens become invalid."""
        with self._unit_of_work_factory() as unit_of_work:
            existing = unit_of_work.admin_accounts.get()
            if existing is None:
                return None
            updated = unit_of_work.admin_accounts.save(
                username=existing.username,
                password_hash=existing.password_hash,
                session_secret=secrets.token_hex(32),
                must_change_password=existing.must_change_password,
            )
            unit_of_work.commit()
            return updated
