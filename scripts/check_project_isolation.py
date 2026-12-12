"""核对四个飞书项目及两个本地研究方向的隔离、参数指纹和调度入口。--offline 跳过飞书只读验证。"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from config.v7 import SCHEDULE, params_snapshot
from scripts import feishu_projects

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
    digest = params_snapshot()["sha256"]
    if digest != "0c8b2d25e984d2e2":
        errors.append("P01 参数 hash 变化 " + digest)
    for task in SCHEDULE:
        if not (ROOT / task["cmd"].split()[0]).is_file():
            errors.append("缺失调度入口 " + task["cmd"])
    local = ("subjective", "discovery")
    for name in local:
        package = ROOT / "research" / name
        if not all((package / file).is_file() for file in ("__main__.py", "README.md")):
            errors.append("本地研究入口缺失 " + name)
        if any(name in task["cmd"] for task in SCHEDULE):
            errors.append("本地研究不应进入调度 " + name)
        for path in package.rglob("*.py"):
            for marker in ("data/live/", "feishu_", "quant_v7", "v7_positions", "v7_fills"):
                if marker in path.read_text(encoding="utf-8"):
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
    others.extend((ROOT / "research/huimaqiang").glob("*.py"))
    p01 = [
        ROOT / "scripts" / name for name in ("pick_v7.py", "exit_v7.py", "quant_v7.py")
    ]
    for files, forbidden in (
        (
            others,
            ("pick_v7.py", "v7_positions.json", "reports/pick_v7", "topdown_v9.py"),
        ),
        (p01, ("theme_intraday", "weibo_intraday", "huimaqiang", "blogger_ledger")),
    ):
        for path in files:
            source = path.read_text(encoding="utf-8")
            for marker in forbidden:
                if marker in source:
                    errors.append(f"{path.name} 跨项目引用 {marker}")
    if not offline:
        from scripts.feishu_merged import list_tabs, tenant_token

        auth = tenant_token()
    projects = {}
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
        p01_hash=digest,
        projects=projects, local_research=local,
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
