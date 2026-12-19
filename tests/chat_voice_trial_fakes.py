"""无网络服务测试夹具。"""
from unittest.mock import patch
from contextlib import contextmanager
import os
from backend.services import chat_voice_trials as trials, chat_voice_samples as samples


class Cache:
    def __init__(self):
        self.items={}

    async def set(self,key,value,*,ex,nx=False):
        assert ex==1800
        if nx and key in self.items:
            return False
        self.items[key]=value
        return True

    async def get(self,key):
        return self.items.get(key)


@contextmanager
def trial_fakes():
    cache=Cache()
    calls=[]
    audio=samples.listening_wav("call", b"\x01\x01"*2400)

    async def redis():
        return cache

    async def generate(sample,target,snapshot,voice,resource):
        assert snapshot.keys()=={"s2s","voice"}
        assert voice.config_version==6 and sample in samples.TEXTS
        calls.append(target)
        return dict(target=target, testing=True, elapsed_ms=153,
                    model="call" if target=="call" else trials.STANDARD if target=="natural" else trials.EXPRESSIVE,
                    duration_ms=100,control=samples.DIRECTIONS.get(target,target),outcome="success"),audio

    async def recognize(resource):
        calls.append("asr")
        return dict(text="合成测试短句",cues=[dict(start_ms=0,end_ms=300,emotion="happy",speech_rate=2,volume=12)],
                    testing=True, outcome="success",passed=True,model="bigmodel",duration_ms=300,elapsed_ms=350)
    with (patch.dict(os.environ, {"DOUBAO_S2S_APP_ID":"demo","DOUBAO_S2S_ACCESS_KEY":"test-secret"}),
          patch.object(trials, "get_redis", redis), patch.object(samples,"generate",generate),
          patch.object(samples,"recognize",recognize),patch.object(samples,"listening_wav",lambda k,d:d)):
        yield calls,cache
