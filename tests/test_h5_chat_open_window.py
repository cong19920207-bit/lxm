"""N71 / N72。跑两端实际的共享状态实现，浏览器交互见 test_chat_voice_capacity.cjs。"""
from pathlib import Path
import subprocess

import pytest


@pytest.mark.parametrize("page", ["frontend/static/js/pages/chat.js", "frontend/pages/chat.html"])
def test_page_uses_formal_messages_only(page):
    code = Path(page).read_text()
    assert "chatSubmissions.observeCapacity(result.data)" in code
    assert "chatSubmissions.carried(record,status)" in code
    assert "if (countOpenPendingUsers()>=5)" in code
    assert "markOpenWindowUsersDelivered" not in code
    assert "getOpenWindowUserRows" not in code


@pytest.mark.parametrize("pending,expected", [
    ([], 0), ([1], 1), ([1, 1, 2], 2), ([1, 2, 3, 4], 4),
    ([1, 2, 3, 4, 5], 5), ([1, 2, 3, 4, 5, 5], 5), ([0, None, "local", 1], 1)
])
def test_capacity_and_delivery_in_production_reconciler(pending,expected):
    import json
    subprocess.run(["node", "-e", """
        global.window = {}
        const assert = require("node:assert/strict")
        require("./frontend/static/js/chat-submissions.js")
        const m = new window.ChatSubmissions.Reconciler({user:()=>"1", active:()=>true})
        m.user = "1"
        m.observeCapacity({pending_message_ids:JSON.parse(process.argv[1]),capacity_revision:"12"})
        m.observeCapacity({pending_message_ids:[99],capacity_revision:"9"})
        m.observeCapacity({state_origin:"unavailable"})
        assert.equal(m.pendingIds.size,Number(process.argv[2]))
        const record = {source_messages:[{source:"user",id:6}]}
        const members = [{source:"user",id:4},{source:"user",id:6},{source:"agent",id:7}]
        assert.deepEqual(m.carried(record,{admission_state:"accepted",carried_messages:members}).map(r=>r.id),[6,4])
        assert.deepEqual(record.source_messages.map(r=>r.id),[6])
        m.detach()
        assert.equal(m.pendingIds.size,0)
        """ ,json.dumps(pending),str(expected)],check=True)
