import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import RefreshToken, User
from core.config import get_settings
from core.exceptions import UnauthorizedError
from core.security import (
    create_access_token,
    generate_refresh_token,
    hash_refresh_token,
    verify_password,
)


class AuthRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def authenticate_user(self, email: str, password: str) -> User:
        stmt = select(User).where(User.email == email.lower().strip())
        user = (await self.session.execute(stmt)).scalar_one_or_none()
        if user is None or not verify_password(password, user.password_hash):
            raise UnauthorizedError("Invalid email or password", code="INVALID_CREDENTIALS")
        return user

    async def get_user_by_id(self, user_id: uuid.UUID) -> User | None:
        stmt = select(User).where(User.id == user_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def issue_token_pair(self, user: User) -> tuple[str, str]:
        settings = get_settings()
        access_token = create_access_token(
            user_id=user.id,
            org_id=user.org_id,
            role=user.role,
            email=user.email,
        )
        raw_refresh = generate_refresh_token()
        rt = RefreshToken(
            id=uuid.uuid4(),
            user_id=user.id,
            org_id=user.org_id,
            token_hash=hash_refresh_token(raw_refresh),
            expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_expire_days),
        )
        self.session.add(rt)
        await self.session.commit()
        return access_token, raw_refresh

    async def rotate_refresh_token(self, raw_refresh_token: str) -> tuple[str, str]:
        token_hash = hash_refresh_token(raw_refresh_token)
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
        rt = (await self.session.execute(stmt)).scalar_one_or_none()
        if rt is None:
            raise UnauthorizedError("Invalid refresh token", code="INVALID_REFRESH_TOKEN")

        now = datetime.now(UTC)
        if rt.revoked_at is not None:
            raise UnauthorizedError("Refresh token already used", code="REFRESH_TOKEN_REUSED")
        if rt.expires_at <= now:
            raise UnauthorizedError("Refresh token expired", code="REFRESH_TOKEN_EXPIRED")

        user = await self.get_user_by_id(rt.user_id)
        if user is None:
            raise UnauthorizedError("User not found", code="INVALID_REFRESH_TOKEN")

        settings = get_settings()
        new_raw_refresh = generate_refresh_token()
        new_rt = RefreshToken(
            id=uuid.uuid4(),
            user_id=user.id,
            org_id=user.org_id,
            token_hash=hash_refresh_token(new_raw_refresh),
            expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        )
        self.session.add(new_rt)
        rt.revoked_at = now
        rt.replaced_by_id = new_rt.id
        await self.session.commit()

        access_token = create_access_token(
            user_id=user.id,
            org_id=user.org_id,
            role=user.role,
            email=user.email,
        )
        return access_token, new_raw_refresh
