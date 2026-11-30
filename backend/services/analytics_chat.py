"""Accepted H5 utterances and their single final round; neither carries message text."""
from sqlalchemy import select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from backend.models.visitor import VisitorChatFact, VisitorEvent
from backend.services.analytics_visits import measure


async def bind_speech(db, conversation_id, user_id, now, reference):
    values = dict(conversation_id=conversation_id, user_id=user_id, accepted_at=now,
                  visitor_id=str(reference.visitor_id), event_id=str(reference.event_id))
    # A reused analytics id must not reject an otherwise valid business send.
    table = VisitorChatFact.__table__
    if db.get_bind().dialect.name == "mysql":
        query = mysql_insert(table).values(**values).on_duplicate_key_update(conversation_id=table.c.conversation_id)
    else:
        query = sqlite_insert(table).values(**values).on_conflict_do_nothing()
    await db.execute(query)


async def complete_speech(db, conversation_id, user_id, round_id):
    await db.execute(update(VisitorChatFact).where(
        VisitorChatFact.conversation_id == conversation_id, VisitorChatFact.user_id == user_id,
        VisitorChatFact.round_id.is_(None)).values(round_id=round_id))


def chat_report(facts):
    event, fact = VisitorEvent, VisitorChatFact
    # Match both server-authenticated identity and device. Either independent HTTP
    # request may arrive first; the verified join is evaluated at read time.
    rows = facts.db.execute(select(event.visit_id, event.occurred_at, event.identity, fact.user_id, fact.round_id)
        .join(fact, (fact.event_id == event.event_id) & (fact.visitor_id == event.visitor_id)).where(
            event.entry == "main/chat", event.action == "chat_speech", event.visit_id.is_not(None),
            event.occurred_at >= facts.window.start, event.occurred_at > facts.cutoff, event.occurred_at < facts.window.end))
    starts, rounds = facts.coverage("chat.starts"), facts.coverage("chat.rounds")
    initiated, completed = set(), {}
    for visit, at, identity, uid, round_id in rows:
        if identity != str(uid):
            continue
        if starts.contains(at):
            initiated.add(visit)
        if rounds.contains(at):
            successes = completed.setdefault(visit, set())
            if round_id:
                successes.add(round_id)
    return {"started": measure(starts, len(initiated)),
            "first": measure(rounds, sum(bool(values) for values in completed.values())),
            "three": measure(rounds, sum(len(values) >= 3 for values in completed.values())),
            "first_rate": measure(rounds, sum(bool(values) for values in completed.values()), len(completed), ratio=True),
            "three_rate": measure(rounds, sum(len(values) >= 3 for values in completed.values()), len(completed), ratio=True)}
