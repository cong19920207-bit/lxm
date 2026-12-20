"""隔离后台的专用请求和两类私有音频引用。"""
from datetime import datetime, timedelta
from uuid import uuid4
from backend.models import ChatGroupAttempt, ConversationLog
from backend.models.admin_user import AdminUser
from backend.models.chat_lifecycle import ChatGeneration, ChatGenerationMessage
from tests.chat_voice_support import resource

GID="aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
AID="bbbbbbbb-bbbb-4bbb-abbb-bbbbbbbbbbbb"
UID="cccccccc-cccc-4ccc-accc-cccccccccccc"
RID="dddddddd-dddd-4ddd-addd-dddddddddddd"


def example():
    return dict(input=dict(environment="test",terminal="iphone_safari",config_version=8,model_id="fixture",
                 prompt_version=6,reply_reason=None,input_types=["voice"],members=[dict(id=1,ordinal=0,included=True)]),
        model=[["reply_mode","voice"],["need_voice_processing",True],["speech_style","gentle"]],
        issues=[],permission={"route":"process","reason":"selected"},restricted=False,
        listening={"outcome":"none"},processing={"path":"voice","calls":1,"reason":"returned"},
        targets=dict(status="verified",items=[dict(ref=str(n),message_id=1,span=[n,n+1],matched=True,
                draft_positions=[n]) for n in (1,3)]),
        arrangement=dict(items=[dict(type=t,style="gentle",digest="hidden") for t in ("voice","text","voice")],
                        source="processed",target_map={"1":[1],"3":[3]}),
        synthesis=dict(state="closed",voice_version="V3",calls={"1.1":dict(call_id="i1",model="standard",
            outcome="success",billed_chars=30),"3.1":dict(call_id="i2",model="standard",outcome="timeout_unknown")},
            results=[dict(position=3,reason="timeout_unknown")],assets={"3":{"object_key":"never-disclose"}}),
        final=dict(items=[dict(position=n,message_id=n+1,type=t,fallback="timeout_unknown" if n==3 else None)
            for n,t in enumerate(("voice","text","text"),1)],targets=[
            dict(ref=str(n),message_ids=[n+1],complete=n==1) for n in (1,3)]),
        memory=dict(window=[1],selected=[dict(id=1,digest="never-disclose")],facts=[
            dict(origin="both",sources=[1],receipt="r1",reason="deduplicated")]))


async def seed(maker):
    now=datetime.utcnow()
    async with maker.begin() as db:
        db.add_all([AdminUser(id=i,username="review"+str(i),role="super_admin",password_hash="fixture") for i in [1,3]])
        db.add(ChatGeneration(generation_id=GID,user_id=1,timing_config_version="test",accepted_at=now,
            deadline_at=now+timedelta(minutes=3),state="success",phase="terminal",state_revision=2,round_id=RID,
            commit_marker=str(uuid4()),decision_at=now,commit_evidence_kind="atomic_decision",terminal_at=now,
            dispatch_state="done",next_dispatch_at=now,reconcile_until=now+timedelta(minutes=4)))
        for mid in range(1,5):
            m=ConversationLog(id=mid,user_id=1,role="user" if mid==1 else "assistant",sort_seq=mid,
                round_id=RID,content="专用原文"+str(mid),message_type="voice" if mid<3 else "text")
            db.add(m)
            await db.flush()
            if mid<3:
                aid=UID if mid==1 else AID
                db.add(resource(m,audio_id=aid,object_key=f"chat-voice/test/{m.role}/2026/12/19/{aid}.mp3"))
        db.add(ChatGenerationMessage(generation_id=GID,user_id=1,conversation_id=1,ordinal=1,in_prompt=True))
        db.add(ChatGroupAttempt(generation_id=GID,user_id=1,group_id=GID,anchor_sort_seq=1,
            operation="send",channel="h5",trigger_message_id=1,requirement=dict(voice_request="prefer_voice"),
            delivery=example(),timing=dict(action=dict(clock_id="c",first=0,t0=0,source="text"),
                result=dict(clock_id="c",page="foreground",t5=4100,t6=4200,t7=5500,voice=4200))))
