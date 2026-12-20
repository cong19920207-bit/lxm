"""§10.4 聊天语音角色入口。对象授权在每次操作时另行检查。"""
from backend.utils.admin_auth import require_role

SUPER = ("super_admin",)
WRITERS = SUPER + ("tech_ops",)
PROMPT = SUPER + ("ai_trainer",)
READERS = WRITERS + ("ai_trainer", "ops_admin", "observer")
OPERATIONS = {
    "summary": READERS,
    "configuration": WRITERS,
    "prompt_preview": PROMPT + ("observer",),
    "prompt_edit": PROMPT,
    "polish": PROMPT,
    "conversation": SUPER + ("ops_admin", "observer"),
    "records": SUPER + ("ops_admin", "observer", "tech_ops"),
    "faults": WRITERS + ("observer",),
    "playback": SUPER,
    "preauthorization": SUPER,
    "alarm": WRITERS,
    "retry_cleanup": WRITERS,
}


def gate(operation):
    return require_role(*OPERATIONS[operation])


def _super(admin):
    return admin.is_active is True and admin.role == "super_admin"


def can_grant(actor, target):
    return _super(actor) and _super(target) and actor.id != target.id


def can_play(actor, *, listed, reason_valid, audit_ready, authorized_item):
    return _super(actor) and all(x is True for x in (listed, reason_valid, audit_ready, authorized_item))


def can_retry_cleanup(actor, *, authorized, failed):
    return actor.is_active is True and actor.role in WRITERS and authorized is True and failed is True
