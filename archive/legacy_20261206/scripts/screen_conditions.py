#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""条件选股：把同一组技术面条件应用到本地面板的**最新交易日**。

与 backtest_conditions.py 共用面板、过滤、排序代码；只算最后一天，不模拟交易。
输出 top_n 只及候选数，供 DSH 插件「AI 策略 → 今日选股」使用。

用法
----
  E:/anaconda3/python.exe scripts/screen_conditions.py --input in.json --output out.json
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import warnings as _warnings
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.backtest_conditions import (  # noqa: E402
    compute_signals, load_panel, load_st, validate,
)


def run(raw: dict) -> dict:
    panel = load_panel()
    dates = panel["dates"]
    last = dates[-1]
    if len(dates) < 21:
        raise RuntimeError("面板历史不足 21 个交易日，无法计算 MA20/20 日涨幅")
    data = dict(raw or {})
    data["start"] = last
    data["end"] = last
    p = validate(data, dates)
    p["_start_idx"] = len(dates) - 1
    p["_end_idx"] = len(dates) - 1
    st_keys, st_map = load_st()
    with _warnings.catch_warnings():
        _warnings.simplefilter("ignore", RuntimeWarning)
        _, counts, st_missing, details = compute_signals(
            panel, p, st_keys, st_map, detail_idx=len(dates) - 1)
    picks = details[: p["top_n"]]
    meta_path = ROOT / "data" / "backtest" / "cache" / "pit_stock_meta.pkl"
    names = {}
    if meta_path.exists():
        try:
            names = {c: v.get("name", "") for c, v in pickle.loads(meta_path.read_bytes())["stocks"].items()}
        except Exception:  # noqa: BLE001
            names = {}
    for r in picks:
        r["name"] = names.get(str(r.get("ts_code") or ""), "")
    warnings = [
        "条件选股：不含题材/LLM/题材闸门/Ridge，不是生产每日推荐。",
        "使用最新面板日；价格未复权，股票池为当前面板（幸存者偏差），ST 过滤仅 2024-01 后。",
        "选股结果给代码/名称与技术面指标，不含买卖点；下单前请自行复核。",
    ]
    if st_missing:
        warnings.append(f"{st_missing} 个交易日在 ST 数据覆盖之前，未执行 ST 过滤。")
    if not picks:
        warnings.append("最新交易日没有符合条件的股票。")
    return {
        "ok": True,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "date": last,
        "params": {k: v for k, v in p.items() if not k.startswith("_")},
        "candidates": int(counts[-1]),
        "picks": picks,
        "warnings": warnings,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="条件选股（最新面板日）")
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    try:
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        result = run(raw)
        code = 0
    except Exception as e:  # noqa: BLE001
        result = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        code = 2
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    if code:
        print("[screen] " + result["error"], file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
