"""核对 A21337 入口、工作簿、策略数据及 P01 历史隔离。--offline 不访问飞书。"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from config.v7 import SCHEDULE, params_snapshot, online_snapshot  # noqa: E402
from config import a21337  # noqa: E402
from online.a21337.cli import status  # noqa: E402
from online.a21337.report import WORKBOOK  # noqa: E402
from online.a21337.risk import resource  # noqa: E402
from research.registry import DIRECTIONS, ongoing  # noqa: E402
from scripts import COMMAND_PACKAGES, feishu_projects  # noqa: E402

EXP = {
    "p01": {
        "title": "P01选股",
        "tabs": {
            "每日信号",
            "选股漏斗",
            "持仓监控",
            "策略说明",
            "逐笔明细",
            "前向对照",
            "策略实验清单",
            "运行日志",
        },
    },
    "huimaqiang": {"title": "回马枪", "tabs": {"回马枪信号", "运行日志"}},
    "blogger": {
        "title": "博主推荐",
        "tabs": {"博主荐股追踪", "博主推荐台账", "博主胜率", "板块追踪", "运行日志"},
    },
    "theme": {
        "title": "盘中主题",
        "tabs": {"框架说明", "视频清单", "研究假设", "核心票库", "运行日志"},
    },
}


def audit(*, offline):
    errors = []
    live = status()
    if live["profile"] != "a21337_limit_v3" or live["sha256"] != a21337.FINGERPRINT:
        errors.append("A21337 版本与入口不一致")
    if (feishu_projects.token("a21337") != WORKBOOK
            or any(feishu_projects.token(key) == WORKBOOK for key in EXP)):
        errors.append("A21337 工作簿未隔离")
    if (resource("risk")["asof"] != a21337.PREVIOUS_DAY
            or resource("prior")["asof"] != a21337.PREVIOUS_DAY
            or resource("labels")["catalog"] != a21337.CONCEPTS):
        errors.append("风险或命名起点异常")
    if (not a21337.SINGLE_POSITION or a21337.BUDGET_BP != 5000
            or a21337.MORNING_STOP != "092300" or live["executor"] != "model"):
        errors.append("A21337 单仓限价、时窗或模型账户约束不一致")
    if any(not (ROOT / line.split()[0]).is_file() for line in live["commands"]):
        errors.append("缺少 A21337 入口")
    digest = params_snapshot()["sha256"]
    if digest != "0c8b2d25e984d2e2":
        errors.append("P01 参数 hash 变化 " + digest)
    active = online_snapshot()
    if active["profile"] != "p01_peer_12_4_19" or active["sha256"] != "5fd30d26240fba23":
        errors.append("归档 P01 参数已变化")
    for task in SCHEDULE:
        if not (ROOT / task["cmd"].split()[0]).is_file():
            errors.append("缺失调度入口 " + task["cmd"])
    archived = [task["cmd"] for task in SCHEDULE if not task.get("paper_only")]
    if sorted(archived) != ["scripts/quant_v7.py push --harness", "scripts/quant_v7.py run --harness"]:
        errors.append("P01 归档命令清单有变化")
    if any(
        task.get("paper_only") and task["cmd"].startswith("scripts/quant_v7.py")
        for task in SCHEDULE
    ):
        errors.append("研究追踪任务不可执行 P01")
    for direction in DIRECTIONS:
        if not (ROOT / direction.guide).is_file():
            errors.append("缺失研究说明 " + direction.guide)
    local = ("concept_roles", "subjective", "discovery")
    for name in local:
        package = ROOT / "research" / name
        if not all((package / file).is_file() for file in ("__main__.py", "README.md")):
            errors.append("本地研究入口缺失 " + name)
        if any(name in task["cmd"] for task in SCHEDULE):
            errors.append("本地研究不应进入调度 " + name)
        for path in package.rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            for marker in (
                "data/live/",
                "feishu_",
                "quant_v7",
                "online.p01",
                "v7_positions",
                "v7_fills",
            ):
                if marker in source:
                    errors.append(f"{name}/{path.name} 引用生产资源 {marker}")
    others = [
        ROOT / "scripts" / name
        for name in (
            "weibo_intraday_scan.py",
            "feishu_blogger_ledger_sync.py",
            "blogger_common.py",
            "feishu_sector_tracker_sync.py",
            "feishu_theme_core_sync.py",
            "huimaqiang_scan.py",
            "feishu_hmq_sync.py",
        )
    ]
    others.extend((ROOT / "research/theme_intraday/scripts").glob("*.py"))
    others.extend((ROOT / "research/concept_roles/intraday").glob("*.py"))
    others.extend((ROOT / "research/huimaqiang").glob("*.py"))
    others.extend((ROOT / "research/blogger").glob("*.py"))
    p01 = sorted((ROOT / "online/p01").glob("*.py"))
    for stem, package in COMMAND_PACKAGES.items():
        command = ROOT / "scripts" / (stem + ".py")
        impl = ROOT.joinpath(*package.split("."), command.name)
        if not impl.is_file() or not command.is_file():
            errors.append("命令或实现缺失 " + stem)
        elif f"from {package} import {stem} as _impl" not in command.read_text("utf-8"):
            errors.append("兼容入口未指向对应实现 " + stem)
    for files, forbidden in (
        (
            [ROOT / "online/__main__.py", ROOT / "scripts/a21337.py",
             ROOT / "engine/a21337_peer.py", *sorted((ROOT / "online/a21337").glob("*.py"))],
            ("from research", "import research", "from online.p01", "import online.p01",
             "artifacts/", "scripts.quant_v7", "from config import v7", "forward_choices"),
        ),
        (
            others,
            ("pick_v7.py", "v7_positions.json", "reports/pick_v7", "topdown_v9.py"),
        ),
        (
            p01,
            (
                "theme_intraday",
                "weibo_intraday",
                "huimaqiang",
                "blogger_ledger",
                "research.concept_roles",
                "research.discovery",
                "research.subjective",
            ),
        ),
    ):
        for path in files:
            source = path.read_text(encoding="utf-8")
            for marker in forbidden:
                if marker in source:
                    errors.append(f"{path.name} 跨项目引用 {marker}")
    if not offline:
        from scripts.feishu_merged import list_tabs, tenant_token

        auth = tenant_token()
    projects = {"a21337": feishu_projects.cfg("a21337")["title"]}
    if not offline and not list_tabs(WORKBOOK, auth):
        errors.append("A21337 工作簿为空或不可见")
    for key, expected in EXP.items():
        cfg = feishu_projects.cfg(key)
        projects[key] = cfg["title"]
        if cfg["title"] != expected["title"]:
            errors.append(f"{key} 项目名称不符")
        if not offline:
            tabs = {s["title"] for s in list_tabs(cfg["spreadsheet_token"], auth)}
            if tabs != expected["tabs"]:
                errors.append(f"{key} 页签差异 {sorted(tabs ^ expected['tabs'])}")
    return dict(
        p01_hash=active["sha256"],
        p01_profile=active["profile"],
        baseline_hash=digest,
        projects=projects,
        local_research=local,
        production_commands=live["commands"],
        production_profile=live["profile"],
        production_hash=live["sha256"],
        research_candidates=[item.key for item in ongoing()],
        online=not offline,
        errors=errors,
        ok=not errors,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    result = audit(offline=parser.parse_args().offline)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["ok"] else 1)
