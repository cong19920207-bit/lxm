"""Per-message inbox routes shared by the two account authentication methods."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.constants import ERR_CHAT_MESSAGE_NOT_FOUND
from backend.database import get_db
from backend.schemas.common import ApiResponse
from backend.schemas import open_chat as wire
from backend.schemas.open_response import result
from backend.services import chat_unread

MessageId = Annotated[int, Field(gt=0, le=2147483647)]


def inbox_router(authenticate) -> APIRouter:
    router = APIRouter()

    @router.get("/unread", responses=result(wire.UnreadSummary, "合并普通回复和主动消息的未读数"))
    async def chat_unread_summary(response: Response, user_id: int = Depends(authenticate),
                                  db: AsyncSession = Depends(get_db)):
        response.headers["Cache-Control"] = "no-store"
        return ApiResponse.ok(data=await chat_unread.unread_summary(db, user_id))

    @router.get("/unread/status", responses={
        **result(wire.UnreadStatus, "按来源核对合计 1 至 100 个消息 ID"),
        422: {"model": wire.InvalidMessageIds, "description": "消息 ID 或总数无效"},
    })
    async def chat_unread_status(response: Response, assistant_id: list[MessageId] | None = Query(None),
                                 agent_id: list[MessageId] | None = Query(None),
                                 user_id: int = Depends(authenticate), db: AsyncSession = Depends(get_db)):
        replies, agents = assistant_id or [], agent_id or []
        if not 1 <= len(replies) + len(agents) <= 100:
            raise HTTPException(422, "Provide between 1 and 100 chat message IDs")
        response.headers["Cache-Control"] = "no-store"
        return ApiResponse.ok(data={"unread": await chat_unread.unread_among(db, user_id, replies, agents)})

    @router.post("/messages/{source}/{message_id}/read", responses=result(wire.MessageRead, "确认单条消息已读，重复提交幂等"))
    async def chat_message_read(source: chat_unread.MessageSource, message_id: int,
                                user_id: int = Depends(authenticate), db: AsyncSession = Depends(get_db)):
        if await chat_unread.mark_message_read(db, user_id, source, message_id) == "missing":
            return ApiResponse.fail(ERR_CHAT_MESSAGE_NOT_FOUND)
        await db.commit()
        return ApiResponse.ok(data={"source": source, "id": message_id, "is_read": True})

    return router
