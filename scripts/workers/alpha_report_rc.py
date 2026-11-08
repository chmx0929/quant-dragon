# -*- coding: utf-8 -*-
"""Alpha / 新数据：拉取券商盈利预测 report_rc，构造日频因子。

因子：
  rc_cov_30     近 30 日该股研报数（覆盖热度）
  rc_org_30     近 30 日覆盖机构数（去重）
  rc_eps_rev_90 最新 FY1 EPS 相对 90 日前的修正幅度（同 quarter 对齐）
  rc_buy_30     近 30 日评级为买入/增持的占比

输出：
  data/backtest/cache/report_rc_2022_2026.pkl   原始明细（缓存）
  data/backtest/cache/rc_factors.pkl            {code: {date: {factor: value}}}

坑（alpha-worker 已验证）：
  - report_rc 的 trade_date= 会被静默忽略，必须用 report_date=
  - 单次返回上限 5000 行，单日 200~3000 行，按日拉安全
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

RAW = ROOT / "data" / "backtest" / "cache" / "report_rc_2022_2026.pkl"
OUT = ROOT / "data" / "backtest" / "cache" / "rc_factors.pkl"


def fetch() -> pd.DataFrame:
    if RAW.exists():
        return pd.read_pickle(RAW)
    import scripts.backtest_plan_portfolio as B

    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date="20220101", end_date="20261106")
    days = cal[cal["is_open"] == 1]["cal_date"].astype(str).tolist()
    frames = []
    t0 = time.time()
    for i, d in enumerate(days, 1):
        try:
            x = pro.report_rc(report_date=d)
            if x is not None and len(x):
                frames.append(x)
        except Exception as e:  # noqa: BLE001
            print(f"[rc] {d} 拉取失败：{e}", file=sys.stderr)
        if i % 100 == 0:
            print(f"[rc] {i}/{len(days)} 已拉 {sum(len(f) for f in frames)} 行，"
                  f"{time.time() - t0:.0f}s", flush=True)
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    df.to_pickle(RAW)
    return df


def build(df: pd.DataFrame) -> dict:
    if df.empty:
        return {}
    df = df.copy()
    df["report_date"] = pd.to_datetime(df["report_date"]).dt.strftime("%Y%m%d")
    df["eps"] = pd.to_numeric(df["eps"], errors="coerce")
    df = df.dropna(subset=["report_date", "ts_code"]).sort_values(["ts_code", "report_date"])
    out: dict[str, dict[str, dict]] = {}
    for code, g in df.groupby("ts_code", sort=False):
        dates = g["report_date"].tolist()
        eps = g["eps"].tolist()
        orgs = g["org_name"].fillna("").tolist()
        ratings = g["rating"].fillna("").tolist()
        quarters = g["quarter"].fillna("").tolist()
        n = len(dates)
        # 每个 (code, quarter) 的最新 EPS 序列
        last_eps: dict[str, tuple[int, float]] = {}
        per_day: dict[str, dict] = {}
        for i in range(n):
            d = dates[i]
            lo = i
            while lo > 0 and _days_between(dates[lo - 1], d) <= 30:
                lo -= 1
            cnt = i - lo + 1
            org_set = {o for o in orgs[lo:i + 1] if o}
            buy = sum(1 for r in ratings[lo:i + 1] if r in ("买入", "增持", "强烈推荐", "推荐"))
            buy_share = buy / cnt if cnt else 0.0
            q = quarters[i]
            if eps[i] == eps[i]:
                prev = last_eps.get(q)
                rev = (eps[i] / prev[1] - 1) if (prev and prev[1] and abs(prev[1]) > 1e-9
                                                and _days_between(dates[prev[0]], d) >= 60) else None
                if prev is None or i > prev[0]:
                    last_eps[q] = (i, eps[i])
            else:
                rev = None
            cur = per_day.setdefault(d, {"rc_cov_30": 0, "rc_org_30": 0,
                                         "rc_eps_rev_90": None, "rc_buy_30": None})
            cur["rc_cov_30"] = cnt
            cur["rc_org_30"] = len(org_set)
            cur["rc_buy_30"] = buy_share
            if rev is not None:
                cur["rc_eps_rev_90"] = rev
        out[code] = per_day
    return out


def _days_between(d1: str, d2: str) -> int:
    return abs((pd.Timestamp(d2) - pd.Timestamp(d1)).days)


def main() -> int:
    df = fetch()
    print(f"[rc] 原始 {len(df)} 行，{df['ts_code'].nunique() if not df.empty else 0} 只", flush=True)
    factors = build(df)
    pd.to_pickle(factors, OUT)
    tot = sum(len(v) for v in factors.values())
    print(f"[rc] 因子已写 {OUT.relative_to(ROOT)}：{len(factors)} 只 / {tot} 个(code,date)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
