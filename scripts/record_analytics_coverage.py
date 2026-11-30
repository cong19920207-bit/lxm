"""Record a verified finite collection interval in the selected environment."""
import argparse
import asyncio
from datetime import datetime, timezone

from sqlalchemy import distinct, func, select

from backend.database import async_session_maker
from backend.models.visitor import VisitorTarotGate
from backend.services.analytics_coverage import SOURCES, record_coverage
from backend.services.analytics_star_facts import snapshot_gate
from backend.services.memory_business_guard import guard_business_write


def instant(value):
    at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise argparse.ArgumentTypeError("请提供带时区的证据时刻")
    return at.astimezone(timezone.utc).replace(tzinfo=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=sorted(SOURCES), required=True)
    parser.add_argument("--start", type=instant, required=True)
    parser.add_argument("--end", type=instant, required=True)
    parser.add_argument("--evidence", required=True, help="构建、收件或业务验证记录编号")
    args = parser.parse_args()
    if args.end > datetime.now(timezone.utc).replace(tzinfo=None):
        parser.error("证据截至时间不能晚于当前时刻")
    async def register():
        async with async_session_maker.begin() as db:
            await guard_business_write(db)
            await db.run_sync(record_coverage, args.source, args.start, args.end, args.evidence)
            if args.source == "star.open_intervals" and args.evidence.startswith("live/"):
                # Existing switch/deck state is knowable at inspection time only.
                known = await db.scalar(select(func.count(distinct(VisitorTarotGate.stream))).where(
                    VisitorTarotGate.effective_at >= args.start))
                if known < 2:
                    await snapshot_gate(db, datetime.now(timezone.utc))
    asyncio.run(register())


if __name__ == "__main__":
    main()
