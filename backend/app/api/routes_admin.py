from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.deps import require_roles
from backend.app.db.models_auth import User
from backend.app.db.session import get_db
from backend.app.schemas.analytics import AdminDashboardMetrics
from backend.app.services.analytics import get_admin_dashboard_metrics

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


@router.get("/dashboard", response_model=AdminDashboardMetrics, status_code=status.HTTP_200_OK)
async def admin_dashboard(
    current_user: User = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
) -> AdminDashboardMetrics:
    return await get_admin_dashboard_metrics(
        db,
        organization_id=current_user.organization_id,
    )
