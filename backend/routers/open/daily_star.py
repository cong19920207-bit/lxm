"""Existing API Keys can use the account's star features. Bulk cleanup stays in H5."""
from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database import get_db
from backend.routers import daily_star
from backend.routers.pet import private_response
from backend.schemas.open_response import OPEN_ERRORS, DetailError, OpenResult
from backend.utils.open_api_auth import get_current_user_by_api_key


class OpenStarRoute(daily_star.StarRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def dispatch(request):
            response = await handler(request)
            # Includes business errors and the sanitized wish validation response.
            private_response(response)
            return response

        return dispatch


async def account(
    uid: int = Depends(get_current_user_by_api_key), db: AsyncSession = Depends(get_db)
) -> int:
    # The key's last-used update is already committed. End the auth read snapshot
    # before acquiring star locks or waiting for a separate greeting session.
    if db.in_transaction():
        await db.rollback()
    return uid


router = APIRouter(
    prefix="/api/open/v1/daily-star",
    tags=["open-daily-star"],
    route_class=OpenStarRoute,
    responses=OPEN_ERRORS,
)
daily_star.register_client_features(
    router, public_user=account, owner=account, cleanup_path="/pages/settings.html"
)

# The same verified card bytes are also available at the shared image URL in the
# published deck. Do not duplicate OSS access or expose storage credentials.
router.add_api_route(
    "/assets/{version}/{card}/{digest}",
    daily_star.tarot_asset,
    methods=["GET"],
    dependencies=[Depends(account)],
    response_class=Response,
    responses={
        200: {"description": "通过发布状态及摘要校验的塔罗图", "content": {
            "image/webp": {"schema": {"type": "string", "format": "binary"}}
        }},
        404: {"model": DetailError, "description": "资源未发布、已撤回或摘要不匹配"},
        503: {"model": DetailError | OpenResult[None], "description": "图片暂不可用或维护中"},
    },
)
