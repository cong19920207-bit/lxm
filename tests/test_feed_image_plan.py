"""STEP-005～007。以冻结的输入和可控随机点核实业务规则。"""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.services import feed_image_plan as plan


def at(value):
    return SimpleNamespace(random=lambda: value)


@pytest.mark.asyncio
async def test_count_intervals_and_origins():
    values = {}
    read = AsyncMock(side_effect=lambda k, default: values.get(k, default))
    for point, expected in ((0,1), (34.99,1), (35,2), (47.49,2), (47.5,3), (59.99,3), (60,4), (69.99,4)):
        assert (await plan.target_count("admin_text", rng=at(point/70), read=read))["target"] == expected
    values.update({key: (100 if name == "2-3" else 0) for name,(key,_) in plan.COUNT_KEYS.items()})
    for p, n in ((0,2), (0.499,2), (0.5,3), (0.999,3)):
        sample = await plan.target_count("admin_ai", rng=at(p), read=read)
        assert sample["target"] == n
    values.update({key: (100 if name == "0" else 0) for name,(key,_) in plan.COUNT_KEYS.items()})
    assert sample["weights"] == {"1":0, "2-3":100, "4":0}
    read.reset_mock()
    manual = await plan.target_count("admin_ai", read=read)
    assert manual == {"target":1, "rule":"zero_weights", "weights":{"1":0,"2-3":0,"4":0},
                      "reason":"有图张数权重全为零，固定尝试 1 张"}
    assert read.await_count == 3
    assert (await plan.target_count("scheduled", read=read))["target"] == 0
    read.reset_mock()
    assert (await plan.target_count("admin_text", 3, read=read))["target"] == 3
    for invalid in (0, 5, True, 2.4):
        with pytest.raises(ValueError):
            await plan.target_count("admin_ai", invalid, read=read)
    read.assert_not_awaited()


def route_body(scores, environment):
    import json
    def rows(keys, values):
        return [{"type":k, "score":v, "reason":"正文画面依据"} for k,v in zip(keys,values)]
    return json.dumps({"subjects":rows(("person","environment"),scores),
                       "environment":rows(("daily","scenery","emotion"),environment)}, ensure_ascii=False)


def test_route_precise_scores_layer_ranking_and_ties():
    weights = {"selfie":40, "daily":30, "scenery":20, "emotion":10}
    def route(raw, w=weights, p=0.4):
        return plan.route_result(raw, {"type_weights":w}, rng=at(p))
    raw = route_body((0.40,0.41), (0.60,0.60,0.33))
    assert route(raw, p=0.59)["image_type"] == "daily"
    scenery = route(raw, p=0.61)
    assert scenery["image_type"] == "scenery" and scenery["ties"]["environment"]["weights"] == {"daily":30,"scenery":20}
    no_tied_weight = dict(weights, daily=0, scenery=0)
    assert route(raw, no_tied_weight, 0.499)["image_type"] == "daily"
    picked = route(raw, no_tied_weight, 0.5)
    assert picked["image_type"] == "scenery" and picked["ties"]["environment"]["method"] == "uniform"
    zero = {k:0 for k in weights}
    tied = route_body((0.4,0.4), (0.6,0.3,0.1))
    assert route(tied, zero, 0.49)["image_type"] == "selfie"
    assert route(tied, zero, 0.5)["ties"]["subject"] == {
        "candidates":["person","environment"],"weights":{"person":0,"environment":0},
        "method":"uniform","selected":"environment"}
    tiny = route_body((0.00001,0.00002),(0.3,0.4,0.1)).replace('2e-05','0.0000100000000000000000000001')
    result = route(tiny, p=0)
    assert result["image_type"] == "scenery" and result["subjects"][0]["score"].endswith("0001")
    assert result["ties"]["subject"] is None
    for bad in ('{}', route_body((True,0.3),(1,0,0)), route_body((1,0),(1,0,0)).replace("scenery","daily")):
        with pytest.raises(ValueError):
            route(bad)


def frame_body(target, event="递茶", *, shared="同一张木桌、清晨窗边自然光"):
    import json
    return json.dumps({"summary_zh":event, "shared":shared, "plans":[
        {"content_zh":event, "description_en":"A visible action in the same setting.",
         "angle":["平视","俯视","侧视","仰视"][i], "shot":["近景","全景","特写","中景"][i],
         "composition":"主体靠左"} for i in range(target)]}, ensure_ascii=False)


def test_four_branches_counts_and_missing_or_duplicate_frames():
    import json
    for image_type, target, purpose in (("selfie",1,"person_single"),("selfie",3,"person_group"),
                                        ("daily",1,"env_single"),("emotion",3,"env_group")):
        conf={"inputs":{"image_type":image_type,"target":target},"purpose":purpose}
        result=plan.extraction_result(frame_body(target), conf)
        assert result["branch"]==purpose and [f["position"] for f in result["plans"]]==list(range(1,target+1))
        if target==3:
            assert result["shared"] and len({f["shot"] for f in result["plans"]})==3
        for wrong in (frame_body(target-1), frame_body(target).replace("A visible action in the same setting.", "中文")):
            with pytest.raises(ValueError):
                plan.extraction_result(wrong, conf)
        if target>1:
            frames=json.loads(frame_body(target))
            frames["plans"][1]=frames["plans"][0]
            with pytest.raises(ValueError):
                plan.extraction_result(json.dumps(frames), conf)


@pytest.mark.parametrize("image_type,target,purpose", [
    ("selfie", 1, "person_single"), ("selfie", 2, "person_group"),
    ("daily", 1, "env_single"), ("scenery", 2, "env_group"),
])
@pytest.mark.parametrize("field,value", [
    ("angle", "selfie angle, slightly high front view"),
    ("shot", "半身 medium close-up"), ("composition", "主体位于画面Ｃ位"),
])
def test_rejects_english_in_each_framing_field(image_type, target, purpose, field, value):
    import json

    raw = json.loads(frame_body(target))
    raw["plans"][-1][field] = value
    with pytest.raises(ValueError, match=field):
        plan.extraction_result(json.dumps(raw), {"purpose": purpose, "inputs": {"image_type": image_type, "target": target}})


def test_group_accepts_named_scene_constraints_and_rejects_empty_values():
    import json

    snapshot = {"inputs": {"image_type": "selfie", "target": 3}, "purpose": "person_group"}
    shared = {"location": "杭州公园", "outfit": "深蓝风衣", "lighting": "晨光"}
    result = plan.extraction_result(frame_body(3, "弯腰捡银杏叶", shared=shared), snapshot)
    for label, value in shared.items():
        assert label in result["shared"] and value in result["shared"]
    assert [item["position"] for item in result["plans"]] == [1, 2, 3]
    for invalid in ({}, {"lighting": " "}, {"": "公园"}, {"lighting": False}, ["晨光"], None):
        with pytest.raises(ValueError):
            plan.extraction_result(frame_body(3, shared=invalid), snapshot)
    single = json.loads(frame_body(1))
    del single["shared"]
    single_snapshot = {"inputs": {"image_type": "selfie", "target": 1}, "purpose": "person_single"}
    assert plan.extraction_result(json.dumps(single), single_snapshot)["shared"] is None
