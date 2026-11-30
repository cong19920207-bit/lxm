"""Deterministic operating-report scenarios for a newly initialized browser fixture."""
from datetime import date, timedelta, timezone
from uuid import UUID, uuid4

from backend.models import FeedComment, FeedLike, FeedPost
from backend.models.visitor import VisitorChatFact
from backend.schemas.visitor import VisitorInput
from backend.services.analytics_coverage import SOURCES, midnight, record_coverage
from backend.services.visitor_events import record


def seed(db, now):
    for source in SOURCES:
        start=midnight(date(2026,11,25) if source=="page.diary" else date(2026,11,1))
        record_coverage(db,source,start,now,"browser-scenario")
    def at(day,minutes=0):
        return midnight(date(2026,11,day))+timedelta(hours=9,minutes=minutes)
    def send(t,device,entry,kind="open",action=None,user="guest",**extra):
        body=VisitorInput(event_id=uuid4(),visitor_id=UUID(int=device) if device else None,entry=entry,kind=kind,
                          action=action,occurred_at=t.replace(tzinfo=timezone.utc),**extra)
        record(db,body,str(user),None,t)
        return str(body.event_id)
    def arrive(t,device,entry,kind="open",user="guest"):
        send(t,device,entry,kind,user=user)
        return send(t+timedelta(milliseconds=1),device,entry,"observe","page_seen",user=user)
    for i in range(1,101):
        arrive(at(5),i,"main/xingyu" if i<=20 else "main/index")
        if i<=12:arrive(at(5,50),i,"main/xingyu")
    for i,entry in ((201,"main/chat"),(202,"main/chat"),(203,"main/chat"),(204,"main/index"),(205,"public/feed")):
        arrive(at(29),i,entry)
    for device in (202,203):
        parent=arrive(at(29,2),device,"main/xingyu","navigate")
        if device==202:
            send(at(29,2)+timedelta(seconds=11),device,"main/xingyu","observe","foreground",parent_event_id=parent,
                 interval_start=(at(29,2)+timedelta(seconds=1)).replace(tzinfo=timezone.utc))
    send(at(29),None,"main/index")
    for j,entry in enumerate(["main/index","main/login","main/settings",None]):
        if entry:arrive(at(28),301+j,entry)
        else:send(at(28),301+j,"main/index")
    conv=1000
    for day,rounds in [(25,[2,1,3]),(26,[2,2]),(27,[1])]:
        for i,count in enumerate(rounds):
            device=450+i
            arrive(at(day),device,"main/chat",user=21)
            for m in range(count):
                conv+=1
                t=at(day,m+1)
                event=send(t,device,"main/chat","observe","chat_speech",user=21)
                db.add(VisitorChatFact(conversation_id=conv,event_id=event,visitor_id=str(UUID(int=device)),
                                       user_id=21,accepted_at=t,round_id=str(uuid4())))
    for day,public in ((23,501),(24,502)):
        for m,device,entry,identity in ((0,501,"main/feed","guest"),(1,501,"main/feed","21"),(50,public,"public/feed","guest")):
            send(at(day,m),device,entry,"identity" if m==1 else "open",user=identity)
            send(at(day,m)+timedelta(seconds=3),device,entry,"observe","post_read",user=identity,subject_id=101)
        for m in (1,41,81):
            send(at(day,m),503,"main/feed",user=21)
            send(at(day,m)+timedelta(seconds=3),503,"main/feed","observe","post_read",user=21,subject_id=102)
    for pid in (101,102,103):
        db.get(FeedPost,pid).scheduled_publish_time=at(2)
    for i in range(1,7):
        t=at(22 if i<4 else 23,i)
        if i<5:db.add(FeedLike(user_id=i,post_id=101,created_at=t))
        db.add(FeedComment(id=i,user_id=i,post_id=101,content="sample",is_hidden=int(i>=5),created_at=t))
    db.flush()

    from backend.models.visitor import VisitorTarotGate
    from backend.models.daily_star_private import StarActivityCount, StarWishDayCount
    from backend.services.analytics_star_facts import success
    for stream,t,enabled in [("deck",at(2),True),("switch",at(2),False),("switch",at(20),True),
                             ("switch",at(20,60),False),("switch",at(21),True),("switch",at(21,60),False)]:
        db.add(VisitorTarotGate(stream=stream,effective_at=t,enabled=enabled))
    for uid in range(1,101):
        minute=1 if uid<=60 else 61
        arrive(at(20,minute),1000+uid,"main/xingyu",user=uid)
        if uid<=12:success(db,uid,"draw",at(20,10))
    for uid in (1,2):arrive(at(21,1),1000+uid,"main/xingyu",user=uid)
    for uid in (1,3):success(db,uid,"draw",at(21,10))
    for day,n in ((20,12),(21,2)):db.add(StarActivityCount(business_date=date(2026,11,day),kind="draw",events=n,members=n))
    for day,n in ((17,2),(18,2),(19,1)):
        for i in range(n):success(db,21,"wish.create",at(day,i))
        db.add(StarWishDayCount(business_date=date(2026,11,day),event_type="create",event_count=n,participant_count=1))
        if n==2:
            success(db,21,"wish.realize",at(day,5))
            db.add(StarWishDayCount(business_date=date(2026,11,day),event_type="realize",event_count=1,participant_count=1))
    for action,ids in (("today_page",(1001,1002)),("today_shown",(1001,)),("public_message_shown",(1001,)),
                       ("select_page",(1001,1002)),("skip",(1001,)),("public_history",(1001,)),
                       ("public_record",(1001,)),("tarot_history",(1002,))):
        for device in ids:send(at(20,10),device,"main/xingyu","observe",action)
    db.flush()
