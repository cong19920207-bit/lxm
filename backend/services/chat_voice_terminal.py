"""既有 ChatGeneration.reason 负责生命周期，失败细因在同一事务写入本组尝试。"""
from backend.constants import ERROR_MESSAGES,ERR_CONTENT_UNSAFE,ERR_LLM_FAILED
from backend.services.chat_voice_history import CLARIFY

INCOMPLETE = "这条消息未处理完成，如有新的收听要求，本次尚未确认"
CHANGE_CHANNEL = "请前往支持语音消息的聊天页面重试"
FAILURES = {
    "conflict":"这些要求没法同时满足，请重新说明",
    "intent_unknown":"这次没能确认你的回复要求",
    "source_missing":"请重新说明希望我怎么回复",
    "history_unresolved":CLARIFY,
    "not_selected":"这次没能发出语音",
    "model_invalid":"这次回复没能生成",
    "content_blocked":ERROR_MESSAGES[ERR_CONTENT_UNSAFE],
}
DENIED = {"content_blocked","conflict","history_unresolved","source_missing","execution_lost","generation_superseded"}


def classify(reason, data, detail=None):
    permission = data.get("permission",{})
    evidence = data.get("listening",{})
    route = permission.get("route")
    code = detail or data.get("failure") or (permission.get("reason") if route in ("failed","status") else None)
    if reason in ("content_blocked","generation_superseded","execution_lost"):
        code = reason
    elif code not in DENIED and reason=="deadline_exceeded":
        code = reason
    elif code in ("invalid_business","invalid_structure","invalid_delivery","processing_invalid",
                  "mode_invalid","not_readable","content_invalid","delivery_claim","listening_claim",
                  "unsupported_fact","reminder_claim","extra_commitment"):
        code = "model_invalid"
    elif code=="action_unverified":
        code = "intent_unknown"
    elif code not in FAILURES and code!="verbatim_mismatch":
        code = reason
    retry = code not in DENIED and not (route in ("status","failed") and not permission.get("retry"))
    note = (code not in ("content_blocked","generation_superseded","execution_lost")
            and evidence.get("outcome") in (None,"unconfirmed"))
    return {"reason":code,"retryable":retry,"listening_unconfirmed":note}


def terminal(gen,attempt):
    data = (attempt.delivery or {}) if attempt else {}
    return data.get("terminal") or classify(gen.reason,data)


def feedback(gen,attempt,choice=None):
    if not gen or gen.state!="failed":
        return {}
    end = terminal(gen,attempt)
    code = end["reason"]
    latest = bool(choice and choice.attempt.generation_id==gen.generation_id)
    eligible = latest and not choice.limited and end["retryable"]
    reason = None if eligible else (code if not end["retryable"] else "limit" if latest else "not_current")
    fields = dict(failure_reason=code,failure_message=FAILURES.get(code,ERROR_MESSAGES[ERR_LLM_FAILED]),
                  can_resend=eligible,retry_denied_reason=reason)
    if end["listening_unconfirmed"]:
        fields["failure_note"] = INCOMPLETE
    if latest:
        fields.update(choice.fields())
    return fields
