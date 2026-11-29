from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.deps import get_current_user
from api.v1.schemas import LoginRequest, MeResponse, RefreshRequest, TokenResponse
from app.db.session import get_db_session
from core.security import TokenPayload
from repositories.auth_repo import AuthRepository

router = APIRouter(prefix="/api/v1", tags=["auth"])


@router.post("/auth/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    session: AsyncSession = Depends(get_db_session),
) -> TokenResponse:
    repo = AuthRepository(session)
    user = await repo.authenticate_user(body.email, body.password)
    access_token, refresh_token = await repo.issue_token_pair(user)
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


@router.post("/auth/refresh", response_model=TokenResponse)
async def refresh(
    body: RefreshRequest,
    session: AsyncSession = Depends(get_db_session),
) -> TokenResponse:
    repo = AuthRepository(session)
    access_token, refresh_token = await repo.rotate_refresh_token(body.refresh_token)
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


@router.get("/me", response_model=MeResponse)
async def me(user: TokenPayload = Depends(get_current_user)) -> MeResponse:
    return MeResponse(
        id=user.sub,
        email=user.email,
        role=user.role,
        org_id=user.org_id,
    )
