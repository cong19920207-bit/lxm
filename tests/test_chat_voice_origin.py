"""N43 / N44 来源验证样本。本地假设的受信任渠道，不能替代接入方证明。"""
from datetime import datetime
from hashlib import sha256

import pytest

from backend.services.chat_voice_origin import H5Submission, MessageOrigin, admission_origin


@pytest.mark.parametrize("channels",[("h5","open"),("open","h5")])
def test_attested_reference_samples(channels):
    samples = []
    for index, (channel, body) in enumerate(zip(channels,("两小时别发语音","现在可以听了")),1):
        item = MessageOrigin(1,index+10,index,datetime(2026,12,19,10,index),channel,
                             channel+"_interactive","controlled-"+str(index),"group",True,
                             sha256(body.encode()).digest())
        event, reason = item.evidence(body,0,len(body))
        assert reason=="verified" and event.channel==channel
        assert (item.user_id,event.message_id,event.order)==(1,index+10,index)
        samples.append(event)
        for kind in ("reported","quotation","replay","system","automation","history"):
            assert item.evidence(body,0,len(body),kind=kind)==(None,kind)
        assert item.evidence(body,0,len(body)+1)==(None,"invalid_span")
    assert samples[0].accepted_at < samples[1].accepted_at


def test_open_key_cannot_mint_interaction_proof():
    assert admission_origin(1,"send","open","m",H5Submission(1,"m"))=="open_key_only"
    assert admission_origin(1,"send","h5","m",{"user_id":1,"request_id":"m"})=="unverified"
    assert admission_origin(1,"resend","h5","m",H5Submission(1,"m"))=="retry_reference"
