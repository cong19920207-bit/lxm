from dataclasses import replace
import pytest

from backend.services.chat_voice_arrangement import final_script, Rejected
from tests.test_chat_voice_arrangement import setup, reviewed, packed, voice, text, LINK
from tests.test_chat_voice_reply import plan

pytestmark = pytest.mark.asyncio
ADDRESS = "明天上午十点（不是下午十点）在三号楼见。"


def read(value, *draft, kind="text", path="voice"):
    line = "🙋逐字读「"+value+"」"+("，同时给出可点击链接" if LINK in draft else "")
    ctx = plan(line)
    first = replace(ctx.turn.inputs[0],message_type=kind)
    ctx = replace(ctx,turn=replace(ctx.turn,inputs=(first,)))
    start = line.index("「")+1
    return setup(*draft,context=ctx,path=path,voice_targets=[
        dict(kind="verbatim",message_id=201,span=[start,start+len(value)],draft_positions=[1])])


@pytest.mark.parametrize("kind",["text","voice"])
@pytest.mark.parametrize("path",["direct","voice"])
async def test_code_point_span_and_bound_spoken_body(kind,path):
    ctx,checked,d = read(ADDRESS,ADDRESS,kind=kind,path=path)
    assert d.targets.status=="verified" and d.permission.voice
    result = await reviewed((ctx,checked,d),packed(voice(ADDRESS),target_map={"t1":[1]}) if path=="voice" else None)
    assert final_script(ctx,d,result,1)==ADDRESS==result.items[0].content
    assert "target_map" not in result.items[0].content
    for modified in ("明天上午十点在三号楼见。",ADDRESS.replace("不",""),ADDRESS.replace("三","四")):
        altered = replace(result,items=(replace(result.items[0],content=modified),))
        with pytest.raises(Rejected,match="verbatim_mismatch"):
            final_script(ctx,d,altered,1)


async def test_mixed_n59_original_and_failure():
    bundle = read("周三不去","周三不去",LINK)
    for changed in ("周三不去","周三去","周三不去呀","周三不去不去"):
        arranged = await reviewed(bundle,packed(voice(changed),text(LINK),target_map={"t1":[1]}))
        assert (arranged.source=="processed")==(changed=="周三不去")
        assert final_script(bundle[0],bundle[-1],arranged,1)=="周三不去"
        assert arranged.items[1].content==LINK and arranged.items[1].type=="text"
        with pytest.raises(Rejected):
            final_script(bundle[0],bundle[-1],arranged,2)


async def test_split_copyable_suffix_before_final_check():
    bundle = read("周三不去","周三不去。"+LINK)
    result = await reviewed(bundle,packed(voice("周三不去"),text(LINK),target_map={"t1":[1]}))
    assert result.source=="processed" and final_script(bundle[0],bundle[-1],result,1)=="周三不去"
    assert result.items[1].content==LINK


@pytest.mark.parametrize("value,draft", [
    ("周三不去","周三去"),("周三去","周三不去"),("周三去","不周三去"),
    ("周三去","周三去还是不去呢"),("周三去","周三去周三去"),("不，去","不去"),
    ("1,000","1000"),("张三先走","张四先走"),("十五分钟","十五秒"),("先吃再睡","先睡再吃")])
async def test_bad_original_cannot_be_repaired_or_sent_as_text(value,draft):
    bundle = read(value,draft)
    assert bundle[-1].permission.reason=="verbatim_mismatch"
    choice = await reviewed(bundle,packed(voice(value),target_map={"t1":[1]}))
    assert not choice.items and choice.source=="failed" and not choice.technical


async def test_only_edges_and_pauses_allowed():
    bundle = read("  明天见，晚安。 ","明天见晚安")
    assert bundle[-1].permission.voice
    choice = await reviewed(bundle,packed(voice("明天见，"),voice("晚安。"),target_map={"t1":[1,2]}))
    assert choice.source=="processed"
    assert [final_script(bundle[0],bundle[-1],choice,i) for i in (1,2)]==["明天见，","晚安。"]
