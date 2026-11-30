"""把同一天象快照映射为十二星座的太阳整宫与少量可复核主题。"""

import json
from functools import lru_cache
from pathlib import Path

from backend.services.daily_star_sky import ASPECTS, BODIES, SIGNS, sign_index

RULE_PATH = Path(__file__).resolve().parents[1] / "constants" / "daily_star_rules_v1.json"
CN_RULE_PATH = RULE_PATH.with_name("daily_star_rules_zh_cn_v1.json")
BODY_ORDER = {body.name: i for i, body in enumerate(BODIES)}


def validate_rules(rules):
    def required(condition, field):
        if not condition:
            raise ValueError(f"星语规则无效：{field}")

    required(isinstance(rules, dict), "rules")
    for field in ("version", "content_status"):
        required(isinstance(rules.get(field), str) and rules[field].strip(), field)
    required(rules.get("signs") == list(SIGNS), "signs")
    houses = rules.get("houses")
    required(isinstance(houses, list) and len(houses) == 12, "houses")
    for i, label in enumerate(houses):
        required(isinstance(label, str) and label.strip(), f"houses[{i}]")
    for field, keys in (("planets", BODY_ORDER), ("motion", ("direct", "retrograde", "uncertain"))):
        values = rules.get(field)
        required(isinstance(values, dict), field)
        for key in keys:
            required(isinstance(values.get(key), str) and values[key].strip(), f"{field}.{key}")
    required(isinstance(rules.get("aspects"), dict), "aspects")
    for angle in ASPECTS:
        item = rules["aspects"].get(str(angle))
        required(
            isinstance(item, dict)
            and isinstance(item.get("theme"), str)
            and item["theme"].strip()
            and type(item.get("balance")) is bool,
            f"aspects.{angle}",
        )
    return rules


@lru_cache(maxsize=3)
def load_rules(version=None):
    paths = {None: CN_RULE_PATH, "lxm-themes-cn-1": CN_RULE_PATH, "themes-test-1": RULE_PATH}
    if version not in paths:
        raise ValueError("未登记的星语规则版本")
    return validate_rules(json.loads(paths[version].read_text(encoding="utf-8")))


def match(snapshot, sign, version=None):
    if snapshot.status != "ready" or sign not in SIGNS:
        raise ValueError("需要有效快照和星座")
    rules = load_rules(version)
    target = SIGNS.index(sign)
    houses = {
        body: (sign_index(snapshot.positions[body]["longitude"]) - target) % 12 + 1 for body in BODY_ORDER
    }
    moon_house = houses["Moon"]
    primary = {
        "body": "Moon",
        "house": moon_house,
        "theme": rules["houses"][moon_house - 1],
        "symbol": rules["planets"]["Moon"],
    }
    candidates = []
    for hit in snapshot.aspects:
        left, right = sorted((hit["left"], hit["right"]), key=BODY_ORDER.__getitem__)
        rule = rules["aspects"][str(hit["angle"])]
        key = (hit["deviation"], BODY_ORDER[left], BODY_ORDER[right], houses[left], houses[right])
        entry = {
            "kind": "aspect",
            "bodies": [left, right],
            "angle": hit["angle"],
            "houses": [houses[left], houses[right]],
            "theme": rule["theme"],
            "balance": rule["balance"],
        }
        candidates.append((key, entry))
    extra = [entry for _, entry in sorted(candidates, key=lambda pair: pair[0])[:2]]
    if not extra:
        for body in ("Sun", "Mercury"):
            item = {"kind": "planet", "body": body, "house": houses[body], "theme": rules["planets"][body]}
            motion = snapshot.positions[body].get("direction")
            if motion in rules["motion"]:
                item["motion"] = rules["motion"][motion]
            extra.append(item)
    return {
        "snapshot_id": snapshot.id,
        "sign": sign,
        "version": rules["version"],
        "content_status": rules["content_status"],
        "houses": houses,
        "primary": primary,
        "auxiliary": extra,
    }
