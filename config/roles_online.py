"""归档的 P01 价格联动单仓规则。仅供复核，当前选股入口见 config.a21337_gh45。"""

from __future__ import annotations

import hashlib
import json

from config import v7

RULE_PROFILE = "p01_peer_12_4_19"
RULE_EFFECTIVE_DATE = "20261214"  # 上海时间，按收盘信号日分界
REFERENCE = "cond-peer-12-4-19-1"
BASE_DIGEST = "0c8b2d25e984d2e2"
CUTOFF = "20:00:00"  # ETF 映射和概念成员的最晚可见时刻
PCT_B, PCT_MAX, ABORT_OPEN_GAP_PCT = 5.5, 9.5, 3.0
TRAIL, HOLD_SESSIONS = 0.05, 4  # 买入日为第 1 个交易日
BURSTS = ((4, 0.045, 0.022), (10, 0.075, 0.038), (20, 0.11, 0.055))
WINDOW, MIN_CORR, MAX_SIZE, FIRST = 60, 0.30, 30, 140
MAX_AGE, STRONG_N, WEAK_N = 120, 4, 2
MOVE, SHARE = 0.01, 0.60
NAMES = ("龙头", "中军", "弹性", "小弟")
# 选股池风险排除层（2026-12-15 收盘信号起生效；不进入 params_snapshot 指纹）
UNLOCK_WINDOW_DAYS = 30
UNLOCK_MIN_RATIO = 1.0
RISK_EFFECTIVE_DATE = "20261215"


def active(as_of: str) -> bool:
    return as_of >= RULE_EFFECTIVE_DATE


def params_snapshot() -> dict:
    """固定入选档位。基础配置漂移需重新回放，并更新上线验收。"""
    base = v7.params_snapshot()["sha256"]
    if base != BASE_DIGEST:
        raise RuntimeError("P01 基础参数发生变化，停止角色信号，须重新验收")
    spec = dict(
        profile=RULE_PROFILE,
        effective_date=RULE_EFFECTIVE_DATE,
        reference=REFERENCE,
        base_sha256=base,
        cutoff=CUTOFF,
        pct_b=PCT_B,
        pct_max=PCT_MAX,
        abort_open_gap=ABORT_OPEN_GAP_PCT,
        max_pos=1,
        avoid_open_rotation=True,
        peer=dict(
            source="peer",
            rules="rotation-v3",
            bursts=BURSTS,
            window=WINDOW,
            min_corr=MIN_CORR,
            max_size=MAX_SIZE,
            first=FIRST,
            age=[1, MAX_AGE],
            strong_n=STRONG_N,
            weak_n=WEAK_N,
            move=MOVE,
            share=SHARE,
            exclude_self=True,
        ),
        rank=["exclude_flex_or_follower_weak", "group_strong", v7.RANK],
        exits=["trail_give", "max_hold", "follow"],
        trail=TRAIL,
        hold_sessions=HOLD_SESSIONS,
        follow_overrides_hold=True,
    )
    raw = json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()
    return dict(spec, sha256=hashlib.sha256(raw).hexdigest()[:16])
