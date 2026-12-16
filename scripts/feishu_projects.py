"""专用写入方显式指定项目。共享运行日志按环境变量、任务名、脚本名路由。"""
import json
import os
import sys
from pathlib import Path

CFG = Path(__file__).resolve().parents[1] / "config/feishu_projects.json"
PROJECTS = ("p01", "huimaqiang", "blogger", "theme", "a21337")


def load():
    return json.loads(CFG.read_text(encoding="utf-8"))


def project(argv=None):
    override = os.environ.get("FEISHU_PROJECT", "").strip()
    if override:
        if override not in PROJECTS:
            raise ValueError(f"未知 FEISHU_PROJECT: {override}")
        return override
    args = list(sys.argv if argv is None else argv)
    # 日志备注可以提及其他项目，不能参与路由。
    text = Path(args[0]).name if args else ""
    for i, arg in enumerate(args):
        if arg == "--task" and i + 1 < len(args):
            text = args[i + 1]
            break
        if arg.startswith("--task="):
            text = arg.partition("=")[2]
            break
    text = text.lower()
    if "a21337" in text:
        return "a21337"
    if "p01" in text:
        return "p01"
    if any(k in text for k in ("回马枪", "huimaqiang", "hmq", "h01")):
        return "huimaqiang"
    if any(k in text for k in ("主题", "theme_intraday", "theme_core")):
        return "theme"
    if any(k in text for k in ("微博", "博主", "板块追踪", "blogger", "weibo", "sector_tracker")):
        return "blogger"
    return "p01"


def cfg(p=None):
    key = project() if p is None else p
    projects = load()
    if key not in PROJECTS or key not in projects:
        raise ValueError(f"缺少飞书项目配置 {key}")
    selected = projects[key]
    sheet = selected.get("spreadsheet_token")
    if not sheet or any(v.get("spreadsheet_token") == sheet for k, v in projects.items() if k != key):
        raise ValueError(f"{key} 表格标识为空或与其他项目重复")
    return selected


def token(p=None):
    return cfg(p)["spreadsheet_token"]


def url(p=None):
    return cfg(p)["url"]
