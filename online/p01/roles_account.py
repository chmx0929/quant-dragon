"""线上单仓约束。只读登记流水及持仓，不把纸面计划或研究交易当成实际成交。"""

from __future__ import annotations

from datetime import datetime
import json

import numpy as np

from config import roles_online as rule, v7
from engine import v7_kill_switch
from . import exit_v7, v7_reconcile
from .roles_archive import digest, lock_for, read_json
from .roles_data import ROOT
from .roles_refresh import SH
from .roles_exit import judge_one, plan


def account(root, as_of):
    live = root / "data/live"
    fills, pos = live / "v7_fills.jsonl", live / "v7_positions.json"
    rows = read_json(pos)["positions"]
    if not isinstance(rows, list) or len(rows) > 1:
        raise ValueError("账户不是有效的单仓持仓视图")
    lines = [
        json.loads(s)
        for s in fills.read_text(encoding="utf8").splitlines()
        if s.strip()
    ]
    if not lines or any(r["date"] > as_of for r in lines):
        raise ValueError("成交台账为空或包含未来成交")
    signature = digest([rows, lines])
    result = v7_reconcile.reconcile(fills, pos)
    if result["status"] != "consistent" or len(result["derived"]) != len(rows):
        raise ValueError("成交流水和持仓视图未对齐，需人工核对")
    return result, signature


def fingerprint(root, day):
    return account(root, day)[1]


def exits(root, cal, m, book, positions):
    day = cal["day"]
    result = dict(
        status="ok" if positions else "empty",
        date=day,
        positions=[],
        n_sell=0,
        generated_at=datetime.now(SH).isoformat(timespec="seconds"),
        rule_profile=rule.RULE_PROFILE,
    )
    if not positions:
        return result
    if len(positions) != 1:
        raise ValueError("单仓计划发现多笔未平仓")
    reports = root / "reports"
    old = exit_v7.load_previous_exit(
        day, archive_dir=reports / "exit_v7_history", latest=reports / "exit_v7.json"
    )
    pos = positions[0]
    t = m.p.pos[pos["entry_date"]]
    if t < 1 or pos["entry_date"] > day:
        raise ValueError("持仓日期无法核对")
    signal = m.p.days[t - 1]
    if not rule.active(signal):
        # 不追溯变更旧仓的退出逻辑。旧仓即使已有卖点，仍占用当晚名额。
        legacy = exit_v7.judge(
            day,
            positions,
            root / "data/backtest/cache/marketx_live.pkl",
            use_tushare=False,
            previous_exit=old,
        )
        if legacy.get("error") or len(legacy["positions"]) != 1:
            raise ValueError("旧仓收盘判定缺失")
        row = legacy["positions"][0]
        row.update(rule_profile=v7.RULE_PROFILE, signal=signal)
        legacy.update(status="ok", rule_profile=v7.RULE_PROFILE)
        if row["action"] == "sell":
            row["sell_date_expected"] = next(iter(cal["upcoming"]), None)
        return legacy
    lock = lock_for(signal, pos["code"], root)
    row = judge_one(book, m.scores, day, pos, signal, lock, upcoming=cal["upcoming"])
    exit_v7.carry_pending_exits([row], old, day)
    if row["action"] == "sell":
        row.update(
            sell_signal_expected_date=row["exit_signal_date"],
            sell_date_expected=next(iter(cal["upcoming"]), None),
            hold_days_left=0,
        )
    result.update(positions=[row], n_sell=int(row["action"] == "sell"))
    return result


def context(cal, m, book, rec, *, root=ROOT):
    day = cal["day"]
    recon, before = account(root, day)
    positions = recon["derived"]
    decision = exits(root, cal, m, book, positions)
    # 账户买价为实际原价，盯市也使用当日原价。无法盯市时保留原风控的提示依据。
    bars = {
        day: {
            c: {"close": float(px)}
            for c, px in zip(m.p.codes, m.p.close[-1], strict=True)
            if np.isfinite(px)
        }
    }
    try:
        kill = v7_kill_switch.evaluate(
            as_of=day,
            mkt=bars,
            fills_path=root / "data/live/v7_fills.jsonl",
            positions_path=root / "data/live/v7_positions.json",
        )
    except Exception as exc:
        kill = dict(
            level="unknown",
            block_new=True,
            basis="error",
            metrics={},
            alerts=[f"账户风控异常 {type(exc).__name__}，禁止新增，原卖单保留"],
        )
    if before != fingerprint(root, day):
        raise ValueError("判定期间账户流水发生变化，请重验")
    return dict(
        historical_replay=False,
        picker="online.p01.roles_pick",
        cutoff=rule.CUTOFF,
        previous=cal["previous"],
        next_day=next(iter(cal["upcoming"]), None),
        data_dates=dict(
            target=day,
            daily=m.p.days[-1],
            etf=day,
            concept=day,
            index=day,
            aligned=True,
            daily_cache="marketx_live_raw.pkl",
            prices=m.p.counts[day],
        ),
        concept_member_observed=rec["concept_member_observed"],
        industry_membership=rec["industry_membership"],
        etf_mapping_as_of=rec["industry_etf"]["mapping_as_of"],
        account_sha256=before,
        reconcile_status=recon["status"],
        exit_decision=decision,
        kill_switch=kill,
        entry_plan=plan(rec, decision, recon, kill),
    ), recon
