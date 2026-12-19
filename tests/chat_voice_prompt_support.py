"""不依赖外部服务的普通聊天和共享模板测试。"""
from datetime import datetime, timezone
import json
import time

import httpx

from backend.services.chat_completed_history import CompletedRound, HistoryCandidates, HistoryMessage
from backend.services.chat_execution_context import RawChatContext, ExecutionIdentity, freeze_chat_context
from backend.services.memory_config_schema import PROMPT_DEFAULTS, vector_effective
from backend.services.memory_effective_config import EffectiveMemoryConfig, counter_profile
from backend.services.memory_token_budget import OfficialTextCounter
from backend.services.prompt_builder import ResolvedPersona
from backend.services.step5_reply_config import MODELS


def Counter():
    def tokenize(request):
        assert request.url.path.endswith("/tokenization")
        texts = json.loads(request.content)["text"]
        return httpx.Response(200,json={"data":[{"index":i,"total_tokens":len(text)}
                                                for i,text in enumerate(texts)]})
    return OfficialTextCounter("https://ark.cn-beijing.volces.com/api/v3", MODELS[0], "fixture",
        client=httpx.AsyncClient(transport=httpx.MockTransport(tokenize)))


def cfg(**limits):
    return EffectiveMemoryConfig("test",vector_effective(None),{**PROMPT_DEFAULTS,**limits},{},{},
        MODELS[0],"ab"*32,target_epoch=1,profiles={"counter":counter_profile(MODELS[0])})


def synthetic_context(**limits):
    now = datetime(2026,1,1,tzinfo=timezone.utc)
    turns = tuple(CompletedRound(str(i),"legacy_round_id",(
        HistoryMessage(i*2-1,"user","之前的问题",now,i*2-1),
        HistoryMessage(i*2,"assistant","之前的回答",now,i*2))) for i in range(1,4))
    modules = dict(system="合成系统",persona="合成人设",user_nickname="合成昵称",
                   relationship="合成等级",emotion="",time_activity="合成时间")
    return RawChatContext(ExecutionIdentity("chat","test",1),cfg(**limits),ResolvedPersona("合成人设","default",None,()),
        now,{},modules,"合成等级",HistoryCandidates(turns,0),(),())


async def freeze(raw,counter):
    return await freeze_chat_context(raw,counter,deadline=time.monotonic()+30)
