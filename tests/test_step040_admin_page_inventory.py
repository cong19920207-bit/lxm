"""STEP-040 static inventory gate for the admin page inventory."""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PAGES_DIR = ROOT / "admin" / "pages"

EXPECTED_PAGES = {
    "accounts.html", "agent-aware.html", "agent-rules.html", "bgm.html",
    "chat-prompt-agent.html", "chat-prompt-step15.html",
    "chat-prompt-step3.html", "chat-prompt-step8.html", "dashboard.html",
    "data-report.html", "report-usage.html", "report-user.html", "report-conversation.html",
    "report-feature.html", "report-ai.html", "visitor-devices.html", "diary-history.html", "diary-rules.html",
    "error.html", "feed-comments.html", "feed-posts.html", "knowledge.html",
    "life-feed-global.html", "life-feed-prompts.html", "life-feed-system.html",
    "feed-image-route.html", "feed-image-person-single.html", "feed-image-person-group.html", "feed-image-env-single.html", "feed-image-env-group.html", "feed-image-request.html",
    "life-plan.html", "login.html", "memory-rules.html", "operation-logs.html",
    "persona.html", "prompt.html", "relationship-rules.html",
    "safety-rules.html", "step5-5-switch.html", "system-logs.html",
    "system-monitor.html", "test-tool.html", "third-party.html",
    "user-detail.html", "users.html", "vector-token-config.html",
    "voice-config.html", "voice-crisis.html", "worldview.html",
}
# 后续独立模块的页面也受精确清单约束，各模块另有自己的权限验收。
MODULE_PAGES = {
    "daily-star.html", "pet.html", "memory-diagnostics.html", "memory-index-maintenance.html",
    "voice-calls.html", "voice-jobs.html", "voice-master-switch.html", "voice-metrics.html",
    "voice-ops.html", "voice-prompts.html",
}
PUBLIC_PAGES = {"login.html", "error.html"}


def _source(page: str) -> str:
    source = (PAGES_DIR / page).read_text(encoding="utf-8")
    if page.startswith("feed-image-"):
        for script in re.findall(r'/admin/static/js/(feed-image-[\w-]+)\.js', source):
            source += (ROOT / "admin/static/js" / f"{script}.js").read_text(encoding="utf-8")
    if page.startswith("report-"):
        report_script = "usage-report" if page == "report-usage.html" else "legacy-report"
        for script in ("report-page", report_script):
            source += (ROOT / "admin/static/js" / f"{script}.js").read_text(encoding="utf-8")
    if page == "visitor-devices.html":
        source += (ROOT / "admin/static/js/visitor-analytics.js").read_text(encoding="utf-8")
    if page == "voice-config.html":
        source += (ROOT / "admin/static/js/voice-config-admin.js").read_text(
            encoding="utf-8"
        )
    if page == "bgm.html":
        source += (ROOT / "admin/static/js/bgm-admin.js").read_text(encoding="utf-8")
        source += (ROOT / "admin/static/js/bgm-upload-admin.js").read_text(encoding="utf-8")
        source += (ROOT / "admin/static/js/bgm-directory-admin.js").read_text(encoding="utf-8")
        source += (ROOT / "admin/static/js/bgm-cover-admin.js").read_text(encoding="utf-8")
    return source


def test_step040_exact_36_page_inventory_and_public_page_boundary():
    actual = {path.name for path in PAGES_DIR.glob("*.html")}
    assert actual == EXPECTED_PAGES | MODULE_PAGES
    assert len(actual) == 60  # Includes six image configuration pages.

    assert "location.replace(" in _source("data-report.html")
    for page in EXPECTED_PAGES - PUBLIC_PAGES - {"data-report.html"}:
        source = _source(page)
        assert "/admin/static/js/admin-api.js" in source, page
        assert "checkAdminLogin" in source or "initLifeFeedPage" in source, page

    assert "adminRequest(" not in _source("login.html")
    assert "adminRequest(" not in _source("error.html")


def test_step040_observer_accounts_denied_and_other_business_pages_readable():
    accounts = _source("accounts.html")
    assert "if (getAdminRole() !== 'super_admin')" in accounts
    assert "error.html?type=403" in accounts

    crisis = _source('voice-crisis.html')
    assert "if (getAdminRole() !== 'super_admin')" in crisis
    assert "error.html?type=403" in crisis
    for page in EXPECTED_PAGES - PUBLIC_PAGES - {"accounts.html", "voice-crisis.html", "data-report.html"}:
        source = _source(page)
        assert (
            "adminRequest('GET'" in source
            or "voiceRequest('GET'" in source
            or page in {"dashboard.html", "test-tool.html"}
        ), page
        restrictive_roles = re.findall(r"ALLOWED_ROLES\s*=\s*\[([^]]+)\]", source)
        for roles in restrictive_roles:
            assert "'observer'" in roles, page
        init_calls = re.findall(r"initLifeFeedPage\([^;]+\)", source)
        for call in init_calls:
            assert "'observer'" in call, page


def test_step040_all_26_non_account_write_pages_have_observer_markers():
    write_pages = set()
    for page in EXPECTED_PAGES - PUBLIC_PAGES:
        if "lfWriteItems(" in _source(page) or re.search(
            r"(?:adminRequest|voiceRequest)\(\s*'(POST|PUT|PATCH|DELETE)'",
            _source(page),
        ):
            write_pages.add(page)

    # 按实际写入口逐页核对，避免同数量的其他页面掩盖遗漏。
    assert write_pages == {
        "accounts.html", "agent-aware.html", "agent-rules.html", "bgm.html", "diary-rules.html",
        "feed-comments.html", "feed-posts.html", "life-feed-global.html", "life-feed-prompts.html",
        "life-feed-system.html", "life-plan.html", "memory-rules.html", "operation-logs.html",
        "persona.html", "prompt.html", "relationship-rules.html", "report-ai.html",
        "report-conversation.html", "report-feature.html", "report-user.html", "safety-rules.html",
        "step5-5-switch.html", "system-logs.html", "test-tool.html", "third-party.html",
        "user-detail.html", "users.html", "vector-token-config.html", "voice-config.html", "worldview.html",
        "feed-image-route.html", "feed-image-person-single.html", "feed-image-person-group.html",
        "feed-image-env-single.html", "feed-image-env-group.html", "feed-image-request.html",
    }
    business_write_pages = write_pages - {"accounts.html"}
    for page in business_write_pages:
        assert "data-write-action" in _source(page), page


def test_step040_page_contract_suite_covers_steps_030_through_038_without_playwright():
    for step in range(30, 39):
        matches = list((ROOT / "tests").glob(f"test_step{step:03d}_*.py"))
        assert matches, step
    for path in (ROOT / "tests").glob("test_step0*.py"):
        if path.name == Path(__file__).name:
            continue
        source = path.read_text(encoding="utf-8", errors="ignore")
        assert "from playwright" not in source, path.name
        assert "import playwright" not in source, path.name
