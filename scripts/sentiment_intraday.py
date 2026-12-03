# -*- coding: utf-8 -*-
"""盘中实时情绪温度分（用腾讯快照算，供 30 分钟扫描 / 盘中卖点使用）。

与 sentiment_daily.py 同口径，但数据来自**实时快照**：
  · 涨跌家数：快照 pct 符号
  · 涨停：现价 ≥ 涨停价（按板块/ST 推算）
  · 炸板：最高价触及涨停价但现价低于涨停价
  · 最高板：取最近一个交易日 limit_list 的 max(limit_times)（盘中无法逐票连板）

输出：reports/sentiment_intraday.json
"""
from __future__ import annotations
import json, pickle, sys
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "reports" / "sentiment_intraday.json"


def clamp(v: float, lo: float, hi: float) -> float:
    return min(100.0, max(0.0, (v - lo) / (hi - lo) * 100.0))


def score_of(up: int, down: int, limit_up: int, broken: int, max_board: int):
    parts = []
    if up + down > 0:
        parts.append((clamp(up / (up + down), 0.30, 0.70), 0.40))
    parts.append((clamp(limit_up, 10, 110), 0.25))
    if limit_up + broken > 0:
        parts.append((clamp(limit_up / (limit_up + broken), 0.35, 0.90), 0.20))
    if max_board > 0:
        parts.append((clamp(max_board, 1, 8), 0.15))
    tw = sum(w for _, w in parts) or 1.0
    return int(round(sum(v * w for v, w in parts) / tw)), [round(v, 1) for v, _ in parts]


def limit_rate(code: str, name: str) -> float:
    n = code.split(".")[0]
    if ("ST" in name) or ("st" in name):
        return 0.05
    if n.startswith(("688", "689", "300", "301")):
        return 0.20
    if n.startswith(("4", "8", "92")):
        return 0.30
    return 0.10


def main() -> int:
    from datahub.realtime import fetch_quotes
    mkt = pickle.loads(sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(str(k) for k in mkt)
    codes = list(mkt[days[-1]])   # 全市场（与日频口径一致）
    q, _ = fetch_quotes(codes)
    _ts = next((v.get("quote_ts") for v in q.values() if v.get("quote_ts")), "")
    _hhmm = _ts[8:12] if len(_ts) >= 12 else ""
    _session = "盘中" if ("0930" <= _hhmm <= "1500") else "收盘后快照"
    up = down = limit_up = broken = 0
    for c, v in q.items():
        px = float(v.get("price") or 0); pc = float(v.get("pre_close") or 0)
        if px <= 0 or pc <= 0:
            continue
        pct = px / pc - 1
        if pct > 0:
            up += 1
        elif pct < 0:
            down += 1
        lim = round(pc * (1 + limit_rate(c, v.get("name") or "")), 2)
        hi = float(v.get("high") or px)
        if px >= lim - 0.005:
            limit_up += 1
        elif hi >= lim - 0.005:
            broken += 1
    lp = ROOT / "data" / "limit" / "limit_list.pkl"
    limits = pickle.loads(lp.read_bytes()) if lp.exists() else {}
    prev = next((d for d in reversed(days) if d in limits), None)
    max_board = max((int(x.get("limit_times") or 1) for x in limits.get(prev, [])), default=0)
    score, parts = score_of(up, down, limit_up, broken, max_board)
    res = {"ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "quote_ts": _ts, "session": _session,
           "date": datetime.now().strftime("%Y%m%d"),
           "score": score, "up": up, "down": down, "limitUp": limit_up, "broken": broken,
           "maxBoard": max_board, "parts": parts}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[情绪快照] 行情 {_ts}（{_session}）分数 **{score}**（涨{up}/跌{down}，涨停{limit_up}，炸板{broken}，最高{max_board}板）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
