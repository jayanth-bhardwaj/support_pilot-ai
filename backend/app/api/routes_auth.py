from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.deps import get_current_user, require_roles
from backend.app.core.security import create_access_token, hash_password, verify_password
from backend.app.db.models_auth import Organization, User
from backend.app.db.session import get_db
from backend.app.schemas.auth import (
    AdminCreateUserRequest,
    AuthTokenResponse,
    LoginRequest,
    OrganizationOut,
    OrganizationRegisterRequest,
    UserOut,
    UserSelfRegisterRequest,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _build_token_response(user: User, organization: Organization) -> AuthTokenResponse:
    token = create_access_token(
        user_id=user.id,
        organization_id=organization.id,
        role=user.role,
        email=user.email,
    )
    return AuthTokenResponse(
        access_token=token,
        token_type="bearer",
        user=UserOut.model_validate(user),
        organization=OrganizationOut.model_validate(organization),
    )


@router.post("/register-org", response_model=AuthTokenResponse, status_code=status.HTTP_201_CREATED)
async def register_organization(
    payload: OrganizationRegisterRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthTokenResponse:
    slug = payload.organization_slug.strip()
    if not slug:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="organization_slug cannot be empty",
        )
    email = payload.admin_email.strip().lower()

    existing_org = await db.execute(select(Organization).where(Organization.slug == slug))
    if existing_org.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Organization slug already exists",
        )

    org = Organization(
        name=payload.organization_name.strip(),
        slug=slug,
    )
    db.add(org)
    try:
        await db.flush()
        admin_user = User(
            organization_id=org.id,
            email=email,
            hashed_password=hash_password(payload.admin_password),
            full_name=payload.admin_full_name.strip(),
            role="admin",
            is_active=True,
        )
        db.add(admin_user)
        await db.commit()
        await db.refresh(org)
        await db.refresh(admin_user)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Organization slug or admin email already exists",
        )

    return _build_token_response(admin_user, org)


@router.post("/register", response_model=AuthTokenResponse, status_code=status.HTTP_201_CREATED)
async def register_user(
    payload: UserSelfRegisterRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthTokenResponse:
    if payload.role is not None and payload.role != "customer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Self-registration is only permitted for customer accounts",
        )

    slug = payload.organization_slug.strip()
    org_result = await db.execute(select(Organization).where(Organization.slug == slug))
    org = org_result.scalar_one_or_none()
    if org is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found",
        )

    email = payload.email.strip().lower()
    existing_user = await db.execute(
        select(User).where(User.organization_id == org.id, User.email == email)
    )
    if existing_user.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User with this email already exists in the organization",
        )

    user = User(
        organization_id=org.id,
        email=email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        role="customer",
        is_active=True,
    )
    db.add(user)
    try:
        await db.commit()
        await db.refresh(user)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User with this email already exists in the organization",
        )

    return _build_token_response(user, org)


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def admin_create_user(
    payload: AdminCreateUserRequest,
    current_user: User = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
) -> UserOut:
    if payload.organization_id is not None and payload.organization_id != current_user.organization_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot create users in another organization",
        )

    email = payload.email.strip().lower()
    existing_user = await db.execute(
        select(User).where(
            User.organization_id == current_user.organization_id,
            User.email == email,
        )
    )
    if existing_user.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User with this email already exists in the organization",
        )

    new_user = User(
        organization_id=current_user.organization_id,
        email=email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        role=payload.role,
        is_active=payload.is_active,
    )
    db.add(new_user)
    try:
        await db.commit()
        await db.refresh(new_user)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User with this email already exists in the organization",
        )

    return UserOut.model_validate(new_user)


@router.post("/login", response_model=AuthTokenResponse, status_code=status.HTTP_200_OK)
async def login(
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthTokenResponse:
    email = payload.email.strip().lower()

    if payload.organization_slug is not None:
        slug = payload.organization_slug.strip()
        stmt = (
            select(User, Organization)
            .join(Organization, User.organization_id == Organization.id)
            .where(Organization.slug == slug, User.email == email)
        )
        result = await db.execute(stmt)
        row = result.first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email, password, or organization",
            )
        user, org = row
    else:
        stmt = (
            select(User, Organization)
            .join(Organization, User.organization_id == Organization.id)
            .where(User.email == email)
        )
        result = await db.execute(stmt)
        rows = result.all()
        if not rows:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )
        if len(rows) > 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Multiple organizations found for this email; specify organization_slug",
            )
        user, org = rows[0]

    if not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    return _build_token_response(user, org)


@router.get("/me", response_model=UserOut, status_code=status.HTTP_200_OK)
async def get_me(current_user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(current_user)
