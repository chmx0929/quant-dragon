# -*- coding: utf-8 -*-
"""拉取财报事件：业绩预告(forecast) / 业绩快报(express)。

为什么（2026-11-05 结论）
  纯量价 + 资金流的 162 因子在 4 个 seed 中只有 1 个为正、中位 -1.5%，
  ⇒ 信号强度低于 seed 噪声。换模型/加因子都无效，只能**换信息源**。
  财报事件（业绩预告、快报）是典型的基本面信息，与量价正交。

接口说明
  · forecast 不支持按 period 批量（会报"ann_date 和 ts_code 至少输入一个"）⇒ 按 ann_date 逐交易日取
  · express 支持 period 批量 ⇒ 按报告期取（12 期即可覆盖 3 年）
  · 只保留**公告日**（ann_date），确保回测时点正确（公告后才知道）

输出 data/alt/events_<start>-<end>.pkl
  {ann_date: {code: {"fc_type": 类型分, "fc_pct": 幅度中值(小数), "ex_yoy": 快报净利同比}}}
"""
from __future__ import annotations

import argparse
import pickle
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"
OUTDIR = ROOT / "data" / "alt"

# 预告类型 → 分数（正=利好）
TYPE_SCORE = {
    "预增": 1.0, "略增": 0.5, "扭亏": 0.8, "续盈": 0.3,
    "预减": -1.0, "略减": -0.5, "首亏": -1.2, "续亏": -0.8,
    "不确定": 0.0,
}


def _num(x):
    try:
        v = float(x)
        return v if np.isfinite(v) else np.nan
    except (TypeError, ValueError):
        return np.nan


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--sleep", type=float, default=0.12)
    a = ap.parse_args()
    OUTDIR.mkdir(parents=True, exist_ok=True)
    mkt = pickle.load(open(MKT, "rb"))
    _ds = sorted(mkt)
    a.start = a.start or _ds[0]
    a.end = a.end or _ds[-1]
    days = [d for d in _ds if a.start <= d <= a.end]
    out_fp = OUTDIR / f"events_{a.start}-{a.end}.pkl"

    cache: dict = {}
    if out_fp.exists():
        try:
            cache = pickle.loads(out_fp.read_bytes())
        except Exception:  # noqa: BLE001
            cache = {}
    todo = [d for d in days if d not in cache]
    print(f"总 {len(days)} 天，已有 {len(cache)}，待拉 {len(todo)}", flush=True)

    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    t0 = time.time()
    if todo:
        for i, d in enumerate(todo, 1):
            rec: dict[str, dict] = {}
            try:
                fc = pro.forecast(ann_date=d)
                for _, r in fc.iterrows():
                    c = str(r["ts_code"])
                    t = str(r.get("type") or "").strip()
                    lo, hi = _num(r.get("p_change_min")), _num(r.get("p_change_max"))
                    mid = np.nanmean([lo, hi]) / 100.0 if np.isfinite(lo) or np.isfinite(hi) else np.nan
                    rec.setdefault(c, {})["fc_type"] = float(TYPE_SCORE.get(t, 0.0))
                    rec[c]["fc_pct"] = float(mid) if np.isfinite(mid) else np.nan
            except Exception as e:  # noqa: BLE001
                print(f"  {d} forecast 失败 {type(e).__name__}", flush=True)
            cache[d] = rec
            time.sleep(a.sleep)
            if i % 50 == 0 or i == len(todo):
                el = time.time() - t0
                print(f"  {i}/{len(todo)} 已用 {el:.0f}s 预计剩余 {el/i*(len(todo)-i):.0f}s", flush=True)
                out_fp.write_bytes(pickle.dumps(cache))

    # 业绩快报：按报告期批量，再按 ann_date 归档
    periods = []
    for y in range(2023, 2027):
        for md in ("0331", "0630", "0930", "1231"):
            p = f"{y}{md}"
            if p[:8] >= a.start[:8] and p[:8] <= "20261231":
                periods.append(p)
    n_ex = 0
    for p in periods:
        try:
            df = pro.express(period=p)
        except Exception:  # noqa: BLE001
            continue
        for _, r in df.iterrows():
            c, ad = str(r["ts_code"]), str(r.get("ann_date") or "")
            if not (len(ad) == 8 and ad.isdigit()) or ad < a.start or ad > a.end:
                continue
            ni, yoy = _num(r.get("n_income")), _num(r.get("yoy_net_profit"))
            cache.setdefault(ad, {}).setdefault(c, {})["ex_yoy"] = (
                float(yoy) / 100.0 if np.isfinite(yoy) else np.nan)
            cache[ad][c]["ex_ni"] = float(ni) if np.isfinite(ni) else np.nan
            n_ex += 1
        time.sleep(a.sleep)

    out_fp.write_bytes(pickle.dumps(cache))
    nfc = sum(1 for d in cache.values() for v in d.values() if "fc_type" in v)
    nex = sum(1 for d in cache.values() for v in d.values() if "ex_yoy" in v)
    print(f"完成 → {out_fp}（{len(cache)} 天 · 预告 {nfc} 条 · 快报 {nex} 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
