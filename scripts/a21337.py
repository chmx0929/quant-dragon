#!/usr/bin/env python3
"""A21337 线上入口（迁移阶段二：研究延伸管线桥接，仅 2026-12-16 首日）。

说明：独立的生产引擎尚未完成；本版本在 2026-12-16 收盘后调用 Codex 研究延伸管线
（forward_source -> forward_panel -> anchor_extension）生成 A21337 的首个 live 信号，
并写入新飞书表。该桥接不是长期生产实现，2026-12-17 之后仍须独立引擎替换。
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import feishu_merged as fm  # noqa: E402
from scripts.feishu_projects import token as project_token  # noqa: E402

PY = sys.executable
ART = ROOT / "artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/guarded/relearn/tapes/decisions/witness/history/anchors/accounts/extension/results"
ARCHIVE = ROOT / "data/live/a21337"
FIRST_SWITCH_DAY = "20261216"
LAST_BRIDGE_DAY = "20261216"
SH = None


def _now():
    return datetime.now()


def _today():
    return _now().strftime("%Y%m%d")


def _run(cmd):
    print("+", " ".join(cmd), flush=True)
    p = subprocess.run(cmd, cwd=ROOT, text=True, encoding="utf-8", errors="replace",
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = p.stdout or ""
    print(out, end="" if out.endswith(chr(10)) else chr(10), flush=True)
    return p.returncode, out


def _prepare(day):
    steps = [
        [PY, "-X", "utf8", "-m", "research.p01.business_grid.discovery.forward_source", "--last", day],
        [PY, "-X", "utf8", "-m", "research.p01.business_grid.discovery.reviewed", "strict", "forward_panel", "--last", day],
        [PY, "-X", "utf8", "-m", "research.p01.business_grid.discovery.reviewed", "strict", "anchor_extension", "--last", day],
    ]
    for cmd in steps:
        rc, _ = _run(cmd)
        if rc != 0:
            return False
    return True


def _parse(day):
    path = ART / day / "decisions.csv"
    if not path.exists():
        return None, "缺少 " + str(path)
    import pandas as pd
    d = pd.read_csv(path, dtype={"day": str})
    q = d[(d.algo.astype(str) == "A21337") & (d.day.astype(str) == day)]
    if len(q) != 1:
        return None, "A21337 决策行数异常: " + str(len(q))
    r = q.iloc[0]
    code = "" if pd.isna(r.get("code")) else str(r.get("code")).strip()
    side = int(r.get("side")) if not pd.isna(r.get("side")) else -1
    branch = "超跌修复" if side == 54 else ("放量启动" if side == 75 else "")
    plan = {
        "date": day,
        "signal_day": day,
        "algo": "A21337",
        "rule": "a21337_v1",
        "source": "research_forward_extension_bridge",
        "side": side,
        "branch": branch,
        "code": code,
        "has_buy": bool(code),
        "entry_cap_pct": 5.0 if side == 54 else (3.0 if side == 75 else None),
        "hold_days": 4 if side == 54 else (10 if side == 75 else None),
        "advance": None if pd.isna(r.get("advance")) else float(r.get("advance")),
        "above20": None if pd.isna(r.get("above20")) else float(r.get("above20")),
        "first": bool(r.get("first")) if not pd.isna(r.get("first")) else None,
        "created_at": _now().isoformat(timespec="seconds"),
    }
    return plan, ""


def _save(plan):
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    p = ARCHIVE / ("plan_" + plan["date"] + ".json")
    p.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    return p


def _feishu_log(note):
    try:
        token = project_token("a21337")
        tok = fm.tenant_token()
        sid = fm.ensure_tab(token, tok, "运行日志", index=8)
        rows = fm.read(sid, token, tok, ncol=4, nrow=80)
        logs = [r for r in rows if r and any(str(x).strip() for x in r)]
        if logs and str(logs[0][0]).strip() == "时间":
            logs = logs[1:]
        logs = [[datetime.now().strftime("%Y-%m-%d %H:%M"), "A21337", "run", note]] + logs
        fm.write(sid, token, tok, [["时间", "任务", "结果", "备注"]] + logs[:80], ncol=4, nrow=100)
        return True
    except Exception as exc:
        print("飞书日志写入失败:", type(exc).__name__, str(exc)[:120], flush=True)
        return False


def _feishu_plan(plan):
    try:
        token = project_token("a21337")
        tok = fm.tenant_token()
        # daily signal
        sid = fm.ensure_tab(token, tok, "A21337每日信号", index=5)
        rows = fm.read(sid, token, tok, ncol=9, nrow=80)
        body = [r for r in rows[1:] if r and any(str(x).strip() for x in r)] if rows else []
        row = [plan["date"], "有候选" if plan["has_buy"] else "无候选", "情绪/涨停门通过",
               plan["branch"], plan["code"], "", "", plan["side"],
               "研究延伸管线桥接；独立引擎待完成"]
        fm.write(sid, token, tok, [["日期", "状态", "市场门", "分支", "证券代码", "证券简称", "锁定概念", "得分", "备注"]] + body + [row], ncol=9, nrow=100)
        # funnel
        sid = fm.ensure_tab(token, tok, "A21337选股漏斗", index=6)
        rows = fm.read(sid, token, tok, ncol=5, nrow=80)
        body = [r for r in rows[1:] if r and any(str(x).strip() for x in r)] if rows else []
        fm.write(sid, token, tok, [["日期", "层级", "通过/剔除", "数量", "备注"]] + body + [[plan["date"], "信号", "有候选" if plan["has_buy"] else "无候选", 1 if plan["has_buy"] else 0, plan["branch"]]], ncol=5, nrow=100)
        # positions
        sid = fm.ensure_tab(token, tok, "A21337持仓监控", index=7)
        fm.write(sid, token, tok, [["日期", "状态", "证券代码", "证券简称", "持仓天数", "买入价", "最新价", "备注"], [plan["date"], "待开盘买入" if plan["has_buy"] else "空仓", plan["code"], "", "", "", "", "桥接首日；独立账户/退出未完成"]], ncol=8, nrow=60)
        return True
    except Exception as exc:
        print("飞书计划写入失败:", type(exc).__name__, str(exc)[:120], flush=True)
        return False


def cmd_run(args):
    day = args.date or _today()
    if day != LAST_BRIDGE_DAY and not args.from_artifacts:
        print("A21337 桥接版仅支持 " + LAST_BRIDGE_DAY + " 首个信号；独立引擎尚未完成，暂停新增。", flush=True)
        return 1
    if not args.from_artifacts:
        if not _prepare(day):
            print("A21337 收盘任务失败：研究延伸管线或数据未就绪；暂停新增。", flush=True)
            return 1
    plan, err = _parse(day)
    if err:
        print("A21337 收盘任务失败：" + err + "；暂停新增。", flush=True)
        return 1
    p = _save(plan)
    print("A21337 " + day + " 信号：" + ("有候选 " + plan["code"] + " " + plan["branch"] if plan["has_buy"] else "无候选/空仓") + "；归档 " + str(p.relative_to(ROOT)), flush=True)
    if not args.no_feishu:
        _feishu_plan(plan)
        _feishu_log("plan saved " + plan["date"] + (" " + plan["code"] if plan["has_buy"] else " empty"))
    return 0


def cmd_push(args):
    day = args.date or _today()
    plans = sorted(ARCHIVE.glob("plan_*.json")) if ARCHIVE.exists() else []
    if not plans:
        if day == FIRST_SWITCH_DAY:
            print("A21337 切换首晨：P01 已归档，首个 A21337 收盘计划于今日 20:00 生成；旧 P01 计划作废，不补发。", flush=True)
            return 0
        print("A21337 晨间核对失败：未找到上一交易日正式计划；暂停新增并核对持仓和既有待卖。", flush=True)
        return 1
    plan = json.loads(plans[-1].read_text(encoding="utf-8"))
    if plan["date"] >= day:
        print("A21337 晨间核对：尚未到计划核验日；仅报告已有计划。", flush=True)
        return 1
    if plan["has_buy"]:
        print("A21337 晨间核对 " + plan["date"] + "：买入计划 " + plan["code"] + "（" + plan["branch"] + "），开盘放弃线 +" + str(plan["entry_cap_pct"]) + "%；只核对计划，不自动下单。", flush=True)
    else:
        print("A21337 晨间核对 " + plan["date"] + "：无候选，空仓；不补发旧计划。", flush=True)
    if not args.no_feishu:
        _feishu_log("morning check " + plan["date"])
    return 0


def main():
    ap = argparse.ArgumentParser(description="A21337 online entry (bridge v0)")
    ap.add_argument("action", choices=["run", "push", "schedule"])
    ap.add_argument("--harness", action="store_true")
    ap.add_argument("--date", default="")
    ap.add_argument("--from-artifacts", action="store_true")
    ap.add_argument("--no-feishu", action="store_true")
    args = ap.parse_args()
    if args.action == "schedule":
        print("A21337：" + ("桥接首日（" + LAST_BRIDGE_DAY + "）；" if LAST_BRIDGE_DAY else "") + "独立生产引擎尚未完成。")
        return 0
    if args.action == "run":
        return cmd_run(args)
    return cmd_push(args)


if __name__ == "__main__":
    raise SystemExit(main())
