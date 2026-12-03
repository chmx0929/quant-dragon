#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选股数据新鲜度检查（带重试）。供 20:00 主选股在出错时兜底。

检查四类数据最新日期是否 >= 目标交易日：
  日线 cache / 行业ETF / 概念指数 / 市值

用法：
  python scripts/check_freshness.py            # 检查一次
  python scripts/check_freshness.py --retry 3 --wait 300   # 最多重试 3 次，每次间隔 5 分钟
退出码：0 全部就绪；3 有落后（打印哪一项差几天）
"""
from __future__ import annotations
import argparse, pickle, sys, time
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))


def latest() -> dict:
    out = {}
    c = sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))
    out["日线"] = str(c[-1].stem).split("_")[-1] if c else "无"
    try:
        e = pickle.loads((ROOT / "data" / "etf" / "industry_etf.pkl").read_bytes())
        first = next(iter(e.values()))
        out["行业ETF"] = str(first.get("dates", ["?"])[-1])
    except Exception as exc:  # noqa: BLE001
        out["行业ETF"] = f"读取失败({type(exc).__name__})"
    try:
        cc = pickle.loads((ROOT / "data" / "ths" / "concept_daily.pkl").read_bytes())
        first = next(iter(cc.values()))
        out["概念"] = str(first.get("dates", ["?"])[-1])
    except Exception as exc:  # noqa: BLE001
        out["概念"] = f"读取失败({type(exc).__name__})"
    try:
        # 注意：目录里有单日文件（basic_20261201-20261201.pkl），排序取末位会取错
        _ends = []
        for f in (ROOT / "data" / "alt").glob("basic_*.pkl"):
            _parts = f.stem.split("-")
            if len(_parts) == 2 and _parts[1].isdigit():
                _ends.append(_parts[1])
        out["市值"] = max(_ends) if _ends else "无"
    except Exception as exc:  # noqa: BLE001
        out["市值"] = f"读取失败({type(exc).__name__})"
    return out


def expected_day() -> str:
    """应达到的最新交易日：交易日 16:00 后 = 今天，否则 = 上一交易日。"""
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    today = datetime.now().strftime("%Y%m%d")
    cal = pro.trade_cal(exchange="SSE", start_date="20261101", end_date=today)
    opens = sorted(str(r["cal_date"]) for _, r in cal.iterrows() if int(r["is_open"]) == 1)
    if not opens:
        return today
    if opens[-1] == today and datetime.now().hour < 16:
        return opens[-2]
    return opens[-1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--retry", type=int, default=0)
    ap.add_argument("--wait", type=int, default=300, help="每次重试间隔秒")
    a = ap.parse_args()
    try:
        exp = expected_day()
    except Exception as exc:  # noqa: BLE001
        print(f"无法取交易日历（{type(exc).__name__}: {exc}），跳过比较，按单次检查处理")
        exp = ""
    for i in range(a.retry + 1):
        cur = latest()
        bad = {k: v for k, v in cur.items() if exp and v != exp}
        print(f"[检查 {i+1}/{a.retry+1}] 目标 {exp or '-'} | " + " ".join(f"{k}={v}" for k, v in cur.items()))
        if not bad:
            print("[OK] 四类数据均已就绪")
            return 0
        if i < a.retry:
            print(f"[落后] {', '.join(bad)} — {a.wait} 秒后重试", flush=True)
            time.sleep(a.wait)
    print(f"[FAIL] 数据未就绪：{', '.join(f'{k}={v}' for k, v in bad.items())}（目标 {exp}）")
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
