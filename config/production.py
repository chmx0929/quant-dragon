# -*- coding: utf-8 -*-
"""旧版题材模型的兼容契约，仅用于历史复核。A21337 的现行配置见 config.a21337_gh45。

下文的生产、主路径和基准均指旧版模型。
所有值都**派生自** `config/strategy.py`，不复制第二份数值；
契约只负责声明与一致性检查，不改变交易逻辑。

用法：
    from config.production import CONTRACT, CONTRACT_HASH, validate
    errors = validate()
"""
from __future__ import annotations

import hashlib
import json

from config import strategy as S

CONTRACT = {
    "strategy_id": "ridge_base13_top1",
    "strategy_label": "Ridge(base13) Top1 / 3日 / 3仓 / 每题材1只",
    "pool_sort": S.POOL_SORT,
    "max_pos": int(S.MAX_POS),
    "position_mode": S.POSITION_MODE,
    "position_pct": round(float(S.EQUAL_WEIGHT_PCT if S.POSITION_MODE == "equal_weight"
                                else S.RISK_PER_TRADE_PCT), 4),
    "daily_top_n": int(S.DAILY_TOP_N),
    "hold_days": int(S.SHORT_HOLD_DAYS),
    "entry_mode": S.ENTRY_MODE,
    "exec_stop_pct": float(S.EXEC_STOP_PCT),
    "exec_exit_mode": S.EXEC_EXIT_MODE,
    # ★ 2026-11-16/17：两道题材层闸门都已关闭（用户决定，依据见 config/strategy.py）。
    #   数值保留是为了「产物契约可追溯」——enabled=False 表示只展示、不拦截。
    "theme_gate": {
        "enabled": bool(S.THEME_GATE_ENABLED),
        "above_ma20": True,
        "min_limit": int(S.THEME_GATE_MIN_LIMIT),
        "max_broken": float(S.THEME_GATE_MAX_BROKEN),
    },
    "stage_gate": {"enabled": bool(S.STAGE_GATE_ENABLED)},
    "stop_atr_mult": float(S.STOP_ATR_MULT),
    "take_profit_atr_mult": float(S.TP_ATR_MULT),
    "max_hold_days": int(S.MAX_HOLD_DAYS),
    "range_skip_buy": bool(S.RANGE_SKIP_BUY),
    "max_mom20_pct": float(S.MAX_MOM20_PCT),
    "theme_gate_enabled": bool(S.THEME_GATE_ENABLED),
    "stage_gate_enabled": bool(S.STAGE_GATE_ENABLED),
    "market_theme_top_k": int(S.MARKET_THEME_TOP_K),
}
CONTRACT_HASH = hashlib.sha1(
    json.dumps(CONTRACT, ensure_ascii=False, sort_keys=True).encode("utf-8")
).hexdigest()[:12]


def validate() -> list[str]:
    """返回不一致项；空列表 = 契约自洽。"""
    e: list[str] = []
    if CONTRACT["max_pos"] < 1:
        e.append("max_pos < 1")
    if CONTRACT["daily_top_n"] < 1:
        e.append("daily_top_n < 1")
    if CONTRACT["daily_top_n"] > CONTRACT["max_pos"]:
        e.append("daily_top_n > max_pos：一天就买满，无法形成 3 日滚动")
    if CONTRACT["position_mode"] == "equal_weight":
        if abs(CONTRACT["max_pos"] * CONTRACT["position_pct"] - 100.0) > 0.01:
            e.append("等权仓位 × max_pos != 100%")
    elif CONTRACT["position_mode"] == "risk":
        if not (0 < CONTRACT["position_pct"] <= 100):
            e.append("risk 模式仓位不在 (0,100]")
    else:
        e.append(f"未知 position_mode: {CONTRACT['position_mode']}")
    if CONTRACT["entry_mode"] not in ("next_open", "pullback"):
        e.append(f"未知 entry_mode: {CONTRACT['entry_mode']}")
    if CONTRACT["exec_exit_mode"] not in ("open", "close"):
        e.append(f"未知 exec_exit_mode: {CONTRACT['exec_exit_mode']}")
    if CONTRACT["hold_days"] < 1:
        e.append("hold_days < 1")
    if CONTRACT["theme_gate"]["min_limit"] < 1:
        e.append("theme_gate.min_limit < 1")
    if not (0 <= CONTRACT["theme_gate"]["max_broken"] <= 1):
        e.append("theme_gate.max_broken 不在 [0,1]")
    return e


if __name__ == "__main__":
    errs = validate()
    print(json.dumps({"contract": CONTRACT, "hash": CONTRACT_HASH,
                      "errors": errs}, ensure_ascii=False, indent=2))
    raise SystemExit(1 if errs else 0)
