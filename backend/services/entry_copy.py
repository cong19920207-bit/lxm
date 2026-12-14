"""成组写入并刷新，提交由包含操作记录的外层事务负责。"""
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.entry_copy import EntryCopyGroup
from backend.schemas.entry_copy import EntryCopyInput


async def create_group(db: AsyncSession, pair: EntryCopyInput) -> EntryCopyGroup:
    group = EntryCopyGroup(**pair.model_dump())
    db.add(group)
    await db.flush()
    return group


async def edit_group(db: AsyncSession, group: EntryCopyGroup, pair: EntryCopyInput) -> None:
    group.first_text, group.second_text = pair.first_text, pair.second_text
    await db.flush()
