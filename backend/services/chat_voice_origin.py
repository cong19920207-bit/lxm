"""按受理时的服务端来源逐条判定。登录凭证与本轮发言的作者是两种依据。"""
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from sqlalchemy import select

from backend.models import ChatGroupAttempt, ConversationLog
from backend.models.chat_lifecycle import ChatGeneration, ChatGenerationMessage, ChatUserState, ChatMessageState
from backend.services.chat_voice_listening import Source


@dataclass(frozen=True)
class H5Submission:
    """只由已认证 H5 新发入口构造，不能通过请求体反序列化。"""
    user_id: int
    request_id: str | None


def admission_origin(uid, operation, channel, raw_key, proof):
    if operation != "send":
        return "retry_reference"
    if channel == "open":
        return "open_key_only"
    if channel != "h5":
        return "non_interactive"
    if not isinstance(proof,H5Submission) or (proof.user_id,proof.request_id)!=(uid,raw_key):
        return "unverified"
    return "h5_interactive"


def author_reason(channel, origin, *, kind="direct"):
    """核对证据类别。当前 v1 入口没有可签发 open_interactive 的验证器。"""
    if kind != "direct":
        return kind if kind in {"reported","quotation","system","automation","history","replay"} else "unverified"
    if channel == "h5" and origin == "h5_interactive":
        return "verified"
    if channel == "open" and origin == "open_interactive":
        return "verified"
    return "open_key_only" if channel=="open" else "unverified"


@dataclass(frozen=True)
class MessageOrigin:
    user_id: int
    message_id: int
    order: int
    accepted_at: datetime
    channel: str
    origin: str
    original_generation_id: str
    group_id: str
    fresh: bool
    body_digest: bytes

    @property
    def reason(self):
        return author_reason(self.channel,self.origin)

    def evidence(self, body, start, end, *, kind="direct"):
        reason = author_reason(self.channel,self.origin,kind=kind)
        if reason != "verified":
            return None, reason
        if not isinstance(body,str) or sha256(body.encode()).digest()!=self.body_digest:
            return None, "message_mismatch"
        if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(body)
                or not body[start:end].strip()):
            return None, "invalid_span"
        # 位置在显式引文中不能作为本人命令。其余转述语义由 Step5 指明，不能据关键词自行发起动作。
        for left,right in (("“","”"),("‘","’"),("「","」"),("『","』"),('"','"'),("`","`")):
            prefix = body[:start]
            inside = (prefix.count(left)%2 if left==right else prefix.rfind(left)>prefix.rfind(right))
            if inside or left in body[start:end] or right in body[start:end]:
                return None, "quotation"
        return Source(self.message_id,self.order,self.accepted_at,self.channel,(start,end)), reason


async def group_origins(db, uid, generation_id):
    """仅查当前有效代，使用每条原始 send 的渠道和时间。换代和显式重试不签发新来源。"""
    current = await db.get(ChatGroupAttempt,generation_id)
    if current is None or current.user_id!=uid:
        return {}
    q = (select(ConversationLog, ChatGroupAttempt, ChatGeneration.accepted_at)
         .join(ChatGroupAttempt, ChatGroupAttempt.trigger_message_id == ConversationLog.id)
         .join(ChatGeneration, ChatGeneration.generation_id == ChatGroupAttempt.generation_id)
         .join(ChatMessageState, ChatMessageState.conversation_id == ConversationLog.id)
         .join(ChatGenerationMessage, ChatGenerationMessage.conversation_id == ConversationLog.id)
         .join(ChatUserState, ChatUserState.user_id == ConversationLog.user_id)
         .where(ChatUserState.user_id==uid, ChatUserState.current_generation_id==generation_id,
                ChatGeneration.user_id==uid, ChatGroupAttempt.user_id==uid, ChatGroupAttempt.operation=="send",
                ChatGroupAttempt.group_id==current.group_id, ChatMessageState.user_id==uid,
                ChatMessageState.effective_generation_id==generation_id, ChatGenerationMessage.user_id==uid,
                ChatGenerationMessage.generation_id==generation_id, ChatGenerationMessage.in_prompt.is_(True),
                ConversationLog.user_id==uid, ConversationLog.role=="user")
         .order_by(ChatGenerationMessage.ordinal))
    output = {}
    for row, attempt, at in await db.execute(q):
        if row.id in output:
            return {}  # 多个原始提交声称同一输入时无法证明唯一来源
        # 已接入的 OpenAPI v1 始终只有 key 证明，历史或伪造的客户端声明也不采信。
        origin = "open_key_only" if attempt.channel == "open" else attempt.origin
        output[row.id] = MessageOrigin(uid,row.id,row.sort_seq,at,attempt.channel,origin,
            attempt.generation_id,current.group_id,attempt.generation_id==generation_id,sha256(row.content.encode()).digest())
    return output
