"""朋友圈目标张数、分层选型及四路画面计划。"""

import json
import random
import unicodedata
from decimal import Decimal

from backend.constants import life_feed_config as config
from backend.services.life_feed_config_service import get_life_feed_config

COUNT_KEYS = {
    "0": (config.CONFIG_FEED_IMAGE_COUNT_0_WEIGHT, config.DEFAULT_FEED_IMAGE_COUNT_0_WEIGHT),
    "1": (config.CONFIG_FEED_IMAGE_COUNT_1_WEIGHT, config.DEFAULT_FEED_IMAGE_COUNT_1_WEIGHT),
    "2-3": (config.CONFIG_FEED_IMAGE_COUNT_2_3_WEIGHT, config.DEFAULT_FEED_IMAGE_COUNT_2_3_WEIGHT),
    "4": (config.CONFIG_FEED_IMAGE_COUNT_4_WEIGHT, config.DEFAULT_FEED_IMAGE_COUNT_4_WEIGHT),
}
TYPE_KEYS = {
    "selfie": (config.CONFIG_FEED_IMAGE_TYPE_SELFIE_WEIGHT, config.DEFAULT_FEED_IMAGE_TYPE_SELFIE_WEIGHT),
    "daily": (config.CONFIG_FEED_IMAGE_TYPE_DAILY_WEIGHT, config.DEFAULT_FEED_IMAGE_TYPE_DAILY_WEIGHT),
    "scenery": (config.CONFIG_FEED_IMAGE_TYPE_SCENERY_WEIGHT, config.DEFAULT_FEED_IMAGE_TYPE_SCENERY_WEIGHT),
    "emotion": (config.CONFIG_FEED_IMAGE_TYPE_EMOTION_WEIGHT, config.DEFAULT_FEED_IMAGE_TYPE_EMOTION_WEIGHT),
}


def weighted(candidates, weights, rng):
    point = rng.random() * sum(weights)
    for candidate, weight in zip(candidates, weights):
        if point < weight:
            return candidate
        point -= weight
    return candidates[-1]


async def read_weights(keys, read=None):
    read = read or get_life_feed_config
    weights = {name: int(await read(key, default)) for name, (key, default) in keys.items()}
    if any(w < 0 for w in weights.values()):
        raise ValueError("配图权重应为非负数")
    return weights


async def target_count(entry, explicit=None, *, rng=random, read=None):
    if entry not in ("scheduled", "admin_text", "admin_ai"):
        raise ValueError("无效发起入口")
    if explicit is not None:
        minimum = 0 if entry == "scheduled" else 1
        if type(explicit) is not int or not minimum <= explicit <= 4:
            raise ValueError("无效目标张数")
        return {"target": explicit, "rule": "explicit", "weights": {}, "reason": None}
    keys = COUNT_KEYS if entry == "scheduled" else {k: v for k, v in COUNT_KEYS.items() if k != "0"}
    w = await read_weights(keys, read)
    if not sum(w.values()):
        auto = entry == "scheduled"
        return {"target": 0 if auto else 1, "rule": "zero_weights", "weights": w,
                "reason": "自动张数权重全为零" if auto else "有图张数权重全为零，固定尝试 1 张"}
    target = weighted([0, 1, 2, 3, 4], [2*w.get("0", 0), 2*w["1"], w["2-3"], w["2-3"], 2*w["4"]], rng)
    return {"target": target, "rule": "scheduled_weights" if entry == "scheduled" else "manual_weights",
            "weights": w, "reason": "自动抽到零张" if target == 0 else None}


def model_object(raw):
    value = raw.strip()
    if value.startswith("```") and value.endswith("```"):
        value = value.split("\n", 1)[-1][:-3].strip()
    data = json.loads(value, parse_float=Decimal)
    if not isinstance(data, dict):
        raise ValueError("模型输出应为对象")
    return data


def ranking(rows, expected):
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise ValueError("候选数量不正确")
    candidates = []
    for row in rows:
        if not isinstance(row, dict) or row.get("type") not in expected:
            raise ValueError("无效候选类型")
        score = row.get("score")
        if type(score) not in (Decimal, int) or not Decimal(score).is_finite() or not 0 <= score <= 1:
            raise ValueError("无效候选分数")
        if not isinstance(row.get("reason"), str) or not row["reason"].strip():
            raise ValueError("缺少分类依据")
        candidates.append({"type": row["type"], "score": str(score), "reason": row["reason"]})
    if {r["type"] for r in candidates} != set(expected):
        raise ValueError("候选重复或缺失")
    return sorted(candidates, key=lambda r: Decimal(r["score"]), reverse=True)


def pick_top(ranked, weights, rng):
    score = Decimal(ranked[0]["score"])
    tied = [r["type"] for r in ranked if Decimal(r["score"]) == score]
    if len(tied) == 1:
        return tied[0], None
    actual = {k: weights[k] for k in tied}
    weighted_tie = sum(actual.values()) > 0
    pick = weighted(tied, list(actual.values()) if weighted_tie else [1] * len(tied), rng)
    return pick, {"candidates": tied, "weights": actual, "method": "weighted" if weighted_tie else "uniform",
                  "selected": pick}


def route_result(raw, snapshot, *, rng=random):
    data = model_object(raw)
    subjects = ranking(data.get("subjects"), ("person", "environment"))
    env = ranking(data.get("environment"), ("daily", "scenery", "emotion"))
    weights = snapshot["type_weights"]
    subject, subject_tie = pick_top(subjects, {"person": weights["selfie"],
        "environment": sum(weights[k] for k in ("daily","scenery","emotion"))}, rng)
    chosen, env_tie = pick_top(env, weights, rng) if subject == "environment" else ("selfie", None)
    return {"source":"automatic", "subject":subject, "image_type":chosen, "subjects":subjects,
            "environment":env, "ties":{"subject":subject_tie, "environment":env_tie}}


def branch_for(image_type, target):
    if image_type not in TYPE_KEYS or type(target) is not int or not 1 <= target <= 4:
        raise ValueError("提炼需要有效类型与正目标张数")
    subject = "person" if image_type == "selfie" else "env"
    return f"{subject}_{'single' if target == 1 else 'group'}"


def required_text(obj, field):
    value = obj.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"缺少画面字段 {field}")
    return value.strip()


class FramingLanguageError(ValueError):
    """逐图取景字段无法用于中文生图请求。"""


def validate_chinese_framing(frame, position):
    invalid = []
    for field, label in (("angle", "角度"), ("shot", "景别"), ("composition", "构图")):
        value = frame.get(field) if isinstance(frame, dict) else None
        text = unicodedata.normalize("NFKC", value) if isinstance(value, str) else ""
        letters = [ch for ch in text if ch.isalpha()]
        if not letters or not all(unicodedata.name(ch, "").startswith(
                ("CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH")) for ch in letters):
            invalid.append(f"{label}（{field}）")
    if invalid:
        raise FramingLanguageError(f"第 {position} 张的{'、'.join(invalid)}必须使用中文")


def extraction_result(raw, snapshot):
    import re

    inputs = snapshot["inputs"]
    branch = branch_for(inputs["image_type"], inputs["target"])
    if branch != snapshot["purpose"]:
        raise ValueError("提炼分支与已固定的类型或张数不一致")
    obj = model_object(raw)
    summary = required_text(obj, "summary_zh")
    if not re.search(r"[\u3400-\u9fff]", summary):
        raise ValueError("缺少中文画面要点")
    plans = obj.get("plans")
    if not isinstance(plans, list) or len(plans) != inputs["target"]:
        raise ValueError("逐图计划数与目标不一致")
    shared = obj.get("shared")
    # 已有模板也会按地点、衣着或光线分别给出共同约束。原始 JSON 保留在尝试回执中。
    if isinstance(shared, dict) and shared and all(
        key.strip() and isinstance(value, str) and value.strip() for key, value in shared.items()
    ):
        shared = "\n".join(f"{key.strip()}：{value.strip()}" for key, value in shared.items())
    if len(plans) > 1:
        if not isinstance(shared, str) or not shared.strip():
            raise ValueError("组图缺少可读的共同约束 shared")
        shared = shared.strip()
    frames, views = [], set()
    for position, item in enumerate(plans, 1):
        if not isinstance(item, dict):
            raise ValueError("无效画面计划")
        frame = {k: required_text(item, k) for k in ("content_zh","description_en","angle","shot","composition")}
        validate_chinese_framing(frame, position)
        if not re.search(r"[\u3400-\u9fff]", frame["content_zh"]) or not re.search(r"[A-Za-z]{2,}", frame["description_en"]):
            raise ValueError("逐图计划须有中文要点及英文化面描述")
        view = tuple(" ".join(frame[k].casefold().split()) for k in ("angle","shot","composition"))
        if view in views:
            raise ValueError("组图取景重复")
        views.add(view)
        frames.append({"position": position, **frame})
    return {"branch": branch, "summary_zh": summary, "shared": shared, "plans": frames}
