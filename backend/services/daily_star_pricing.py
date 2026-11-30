"""按请求时已核对的 DeepSeek 公开牌价估算。用量缺项不推算。"""

from datetime import date, timezone
from decimal import Decimal

from backend.services.daily_star_runtime import SHANGHAI

SOURCE = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"
AS_OF = date(2026, 11, 29)
OFF_PEAK = {"deepseek-flash": ("0.02", "1", "4"), "deepseek-v4-pro": ("0.15", "4.5", "13.5")}
MODELS = {
    "deepseek-v4.1-flash-1017": "deepseek-flash",
    "deepseek-v4-pro-0813": "deepseek-v4-pro",
    "deepseek-flash": "deepseek-flash",
    "deepseek-v4-pro": "deepseek-v4-pro",
}


def estimate(model, usage, at):
    canonical = MODELS.get(str(model).lower())
    if canonical is None or not isinstance(usage, dict):
        return None
    local = at.astimezone(SHANGHAI)
    if local.date() < AS_OF:
        return None
    peak = local.weekday() < 5 and (9 <= local.hour < 12 or 14 <= local.hour < 18)
    # 2026 年 11 月 29 日至年末没有全国法定节假日；未知假日历不选择高峰价。
    if peak and local.year != 2026:
        return None
    counts = [
        usage.get(k) for k in ("prompt_cache_hit_tokens", "prompt_cache_miss_tokens", "completion_tokens")
    ]
    if not all(type(n) is int and n >= 0 for n in counts) or sum(counts[:2]) != usage.get("prompt_tokens"):
        return None
    rates = [Decimal(x) * (2 if peak else 1) for x in OFF_PEAK[canonical]]
    total = sum(rate * n for rate, n in zip(rates, counts)) / 1_000_000
    return {
        "amount": format(total, "f"),
        "currency": "CNY",
        "as_of": str(AS_OF),
        "source": SOURCE,
        "period": "peak" if peak else "off_peak",
        "unit": "每百万 Token",
        "rates": [str(r) for r in rates],
        "cache_hit": counts[0],
        "cache_miss": counts[1],
    }
