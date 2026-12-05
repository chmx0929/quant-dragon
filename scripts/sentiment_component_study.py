# -*- coding: utf-8 -*-
"""情绪分「分项升级」可行性检验：现有 4 分项 vs THS 特色指数。

只做统计，不改口径：
  · 现有分项：宽度 / 涨停家数 / 封板率 / 最高板（来自 sentiment_daily 的 components）；
  · 候选分项：THS「昨日涨停表现(883900)」「昨日炸板股(883918)」「同花顺热股(883910)」当日涨跌幅；
  · 检验：候选与「次日/当日市场状态」的相关性，以及与现有分数的相关性（要低才叫增量）。

用法：python scripts/sentiment_component_study.py
"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))


def _series(blob: dict) -> dict:
    out = {}
    for k, v in blob.items():
        if isinstance(v, dict) and "close" in v:
            out[k] = v["close"]
    return out


def main() -> int:
    idx = pickle.loads((ROOT / "data" / "ths" / "idx_daily.pkl").read_bytes())
    def pct_series(code: str) -> dict:
        d = idx.get(code) or {}
        return {k: float(v.get("pct_chg") or 0) for k, v in d.items()}
    cands = {
        "昨日涨停表现(883900)": pct_series("883900.TI"),
        "昨日炸板股(883918)": pct_series("883918.TI"),
        "同花顺热股(883910)": pct_series("883910.TI"),
        "昨日高振幅(883906)": pct_series("883906.TI"),
    }
    sent = pickle.loads((ROOT / "data" / "sentiment" / "series.pkl").read_bytes())
    mkt = pickle.loads(sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(mkt)

    def breadth(d: str) -> float:
        row = mkt.get(d) or {}
        up = sum(1 for v in row.values() if float(v.get("pct_chg") or 0) > 0)
        dn = sum(1 for v in row.values() if float(v.get("pct_chg") or 0) < 0)
        return up / (up + dn) if (up + dn) else float("nan")

    import statistics as st

    def corr(xs, ys):
        pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None
                 and x == x and y == y]
        if len(pairs) < 30:
            return float("nan"), 0
        xs, ys = zip(*pairs)
        mx, my = st.mean(xs), st.mean(ys)
        sx = (sum((x - mx) ** 2 for x in xs) / len(xs)) ** 0.5
        sy = (sum((y - my) ** 2 for y in ys) / len(ys)) ** 0.5
        if sx == 0 or sy == 0:
            return float("nan"), len(pairs)
        cov = sum((x - mx) * (y - my) for x, y in pairs) / len(pairs)
        return cov / (sx * sy), len(pairs)

    dates = [d for d in days if d in sent]
    s = [sent[d] for d in dates]
    b = [breadth(d) for d in dates]
    # 次日宽度（预测力：候选分项 vs 下一交易日宽度）
    nxt = []
    for i, d in enumerate(dates):
        nxt.append(breadth(days[days.index(d) + 1]) if days.index(d) + 1 < len(days) else float("nan"))

    print("样本", len(dates), "个交易日")
    print(f"\n现有情绪分 vs 宽度: r={corr(s, b)[0]:.3f}")
    rows = []
    for name, ser in cands.items():
        v = [ser.get(d) for d in dates]
        r_now = corr(v, s)[0]
        r_breadth = corr(v, b)[0]
        r_next = corr(v, nxt)[0]
        rows.append((name, r_now, r_breadth, r_next, sum(1 for x in v if x is not None)))
        print(f"{name:<22} vs 分数 r={r_now:+.3f} | vs 宽度 r={r_breadth:+.3f} | vs 次日宽度 r={r_next:+.3f} | 覆盖 {rows[-1][4]}")
    out = ROOT / "reports" / "sentiment_components_20261205.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"n_days": len(dates),
                               "current_vs_breadth": corr(s, b)[0],
                               "candidates": [{"name": x[0], "r_score": x[1], "r_breadth": x[2],
                                               "r_next_breadth": x[3], "n": x[4]} for x in rows]},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n产物:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
