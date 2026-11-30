from copy import deepcopy
from types import SimpleNamespace

import pytest

from backend.services import daily_star_rules as rules
from backend.services.daily_star_sky import SIGNS


def sky(aspects=()):
    values = {"Sun": 0, "Moon": 359.9, "Mercury": 30, "Venus": 60, "Mars": 150, "Jupiter": 250, "Saturn": 180}
    return SimpleNamespace(
        id="snap",
        status="ready",
        positions={k: {"longitude": v} for k, v in values.items()},
        aspects=list(aspects),
    )


def test_all_twelve_whole_sign_houses_and_no_aspect():
    moon_houses = [12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1]
    for i, sign in enumerate(SIGNS):
        hit = rules.match(sky(), sign)
        assert hit["houses"]["Moon"] == hit["primary"]["house"] == moon_houses[i]
        assert hit["houses"]["Sun"] == ([1] + moon_houses[:-1])[i]
        assert hit["primary"]["body"] == "Moon" and hit["snapshot_id"] == "snap"
        assert (
            hit["version"] == "lxm-themes-cn-1"
            and hit["content_status"] == "项目原创生活灵感候选稿"
            and len(hit["auxiliary"]) == 2
        )
        assert rules.match(sky([]), sign, "themes-test-1")["content_status"] == "测试数据"
        assert all(e["kind"] == "planet" for e in hit["auxiliary"])


def test_equal_deviation_has_fixed_order_and_conflict_is_balanced():
    hits = [
        {"left": "Moon", "right": "Saturn", "angle": 180, "deviation": 0.1},
        {"left": "Sun", "right": "Venus", "angle": 60, "deviation": 0.1},
        {"left": "Mars", "right": "Jupiter", "angle": 90, "deviation": 2},
    ]
    a = rules.match(sky(hits), "aries")
    assert a == rules.match(sky(reversed(hits)), "aries")
    assert [(e["bodies"], e["balance"]) for e in a["auxiliary"]] == [
        (["Sun", "Venus"], False),
        (["Moon", "Saturn"], True),
    ]


@pytest.mark.parametrize(
    "field,child", [("version", None), ("planets", "Moon"), ("aspects", "120"), ("motion", "direct")]
)
def test_partial_rule_file_is_rejected_with_field(field, child):
    invalid = deepcopy(rules.load_rules())
    del (invalid if child is None else invalid[field])[field if child is None else child]
    with pytest.raises(ValueError, match=field if child is None else field + "[.]" + child):
        rules.validate_rules(invalid)
