"""核对 A21337 的版本、输入、飞书路由和依赖。只读，不访问远端服务。"""

import argparse
import ast
from importlib.util import resolve_name
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import a21337 as cfg  # noqa: E402
from online.a21337.cli import status  # noqa: E402
from online.a21337.report import WORKBOOK  # noqa: E402
from online.a21337.risk import resource  # noqa: E402
from scripts import feishu_projects  # noqa: E402


def audit(*, offline=True):
    errors = []
    active = status()
    digest = hashlib.sha256(
        json.dumps(cfg.PARAMETERS, sort_keys=True).encode()
    ).hexdigest()[:16]
    if not (
        active["profile"] == cfg.RULE_PROFILE == "a21337_limit_v4"
        and active["fingerprint"] == digest == cfg.FINGERPRINT == "bf664a9aff884408"
        and active["status"] == "active"
        and active["executor"] == "model"
        and cfg.ORIGIN
        < cfg.PREVIOUS_DAY
        == cfg.FIRST_RUN
        == active["first_run"]
        == "20261217"
        and cfg.EFFECTIVE == "20261218"
    ):
        errors.append("线上策略、指纹或交接版本不一致")
    if feishu_projects.token("a21337") != WORKBOOK:
        errors.append("飞书工作簿不匹配")
    if (
        resource("risk")["asof"] != cfg.ORIGIN
        or resource("prior")["asof"] != cfg.ORIGIN
        or resource("labels")["catalog"] != cfg.CONCEPTS
    ):
        errors.append("风险或命名底表不匹配")
    if not (
        cfg.SINGLE_POSITION
        and cfg.LEADER.cap == -50
        and cfg.BREAKOUT.cap == 0
        and (cfg.WINDOW, cfg.BUDGET_BP, cfg.REDUCED_BP, cfg.MOMENTUM_MIN)
        == (12, 5000, 2500, 5.0)
        and cfg.MORNING_STOP == "092300"
    ):
        errors.append("限价、动量、预算或晨核截止时间错误")
    if len(active["commands"]) != 2 or not all(
        (ROOT / c.split()[0]).is_file() for c in active["commands"]
    ):
        errors.append("两个任务的入口不完整")
    files = [
        *sorted((ROOT / "online").rglob("*.py")),
        ROOT / "engine/a21337_peer.py",
        ROOT / "config/a21337.py",
        *(
            ROOT / "scripts" / name
            for name in (
                "a21337.py",
                "feishu_merged.py",
                "feishu_projects.py",
                "feishu_track_sheet.py",
            )
        ),
    ]
    for path in files:
        source = path.read_text(encoding="utf-8")
        modules = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                modules.update(x.name for x in node.names)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if node.level:
                    # 例如 .archive 是在线账本模块，不能当成根目录下的历史归档。
                    package = ".".join(path.relative_to(ROOT).parent.parts)
                    mod = resolve_name("." * node.level + mod, package)
                modules.add(mod)
                modules.update(mod + "." + x.name for x in node.names)
        if any(
            m.split(".")[0] in {"tests", "probes", "research", "artifacts", "archive"}
            or m.startswith(
                ("online.p01", "scripts.quant_v7", "config.v7", "engine.v7")
            )
            for m in modules
        ) or any(x in source for x in ("artifacts/", "research/", "tests/release/")):
            errors.append("存在旧策略或离线依赖 " + path.relative_to(ROOT).as_posix())
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="始终离线，保留原参数")
    parser.parse_args()
    failures = audit()
    print(
        json.dumps(dict(offline=True, **status(), errors=failures), ensure_ascii=False)
    )
    raise SystemExit(int(bool(failures)))
