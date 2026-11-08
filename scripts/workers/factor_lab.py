# -*- coding: utf-8 -*-
"""因子工厂：从现有 PIT 面板生成 256+ 候选因子，并做单因子 IC 体检。

设计原则（对齐机构）：
- 候选池要宽（256+），入模要窄（IC/相关性筛选后 20–30 个）；
- 全部因子只用 t 日及以前数据，标签用 t+1~t+3 收益，严格无前视；
- 行业相对变换用当日行业中位数，不用未来行业分类。

因子族（43 个基础）：
  动量/反转 7、波动 5、换手 4、量比 4、均线偏离 5、
  价量相关 4、偏度/峰度 4、新高新低 4、振幅 3、位置 3

变换（每个基础因子 6 种，共 258）：
  raw / diff5 / z20 / ind_rel / rank20 / rank60
外加 QMJ 15 个（另一个脚本），候选池 273。

输出：
  data/backtest/cache/factor_lab.pkl   {factor_name: DataFrame(date×code)}
  artifacts/workers/factor_ic_lab.json 单因子 IC 体检
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
CACHE = ROOT / "data" / "backtest" / "cache"
OUT = CACHE / "factor_lab.pkl"
IC_OUT = ROOT / "artifacts" / "workers" / "factor_ic_lab.json"


def load_panel():
    import pickle
    d = pickle.loads((CACHE / "marketx_20220104_20261106.pkl").read_bytes())
    rows = []
    for day, mp in d.items():
        for code, r in mp.items():
            rows.append((day, code, r.get("open"), r.get("high"), r.get("low"),
                         r.get("close"), r.get("vol"), r.get("amount")))
    df = pd.DataFrame(rows, columns=["date", "code", "open", "high", "low",
                                     "close", "vol", "amt"])
    out = {}
    for f in ("open", "high", "low", "close", "vol", "amt"):
        out[f] = df.pivot(index="date", columns="code", values=f).sort_index()
    return out


def base_factors(m):
    c, o, h, l, v, a = (m[k] for k in ("close", "open", "high", "low", "vol", "amt"))
    ret = c.pct_change()
    f = {}
    for n in (1, 3, 5, 10, 20, 60, 120):
        f[f"ret{n}"] = c.pct_change(n)
    for n in (5, 10, 20, 60, 120):
        f[f"std{n}"] = ret.rolling(n).std()
    shares = (a / c).replace([np.inf, -np.inf], np.nan)
    for n in (5, 10, 20, 60):
        f[f"turn{n}"] = shares.rolling(n).mean() / shares.rolling(60).mean()
    for n in (5, 10, 20, 60):
        f[f"vr{n}"] = v / v.rolling(n).mean()
    for n in (5, 10, 20, 60, 120):
        f[f"ma{n}"] = c / c.rolling(n).mean() - 1
    for n in (5, 10, 20, 60):
        f[f"corr{n}"] = c.rolling(n).corr(v)
    for n in (20, 60):
        f[f"skew{n}"] = ret.rolling(n).skew()
        f[f"kurt{n}"] = ret.rolling(n).kurt()
    for n in (20, 60):
        f[f"hh{n}"] = c / c.rolling(n).max() - 1
        f[f"ll{n}"] = c / c.rolling(n).min() - 1
    for n in (5, 20, 60):
        f[f"amp{n}"] = (h - l) / c.shift(1)
    for n in (20, 60, 120):
        rng = (c.rolling(n).max() - c.rolling(n).min()).replace(0, np.nan)
        f[f"pos{n}"] = (c - c.rolling(n).min()) / rng
    return f


def industry_map():
    import pickle
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())
    return {c: (v or {}).get("industry", "未知") for c, v in meta.get("stocks", {}).items()}


def transforms(base, ind):
    out = {}
    codes = list(base["ret20"].columns)
    ind_s = pd.Series({c: ind.get(c, "未知") for c in codes})
    for name, df in base.items():
        out[name] = df
        out[f"{name}_diff5"] = df - df.shift(5)
        out[f"{name}_z20"] = (df - df.rolling(20).mean()) / df.rolling(20).std()
        med = pd.DataFrame(index=df.index, columns=df.columns, dtype="float64")
        for _, grp in ind_s.groupby(ind_s):
            cols = [c for c in grp.index if c in df.columns]
            if cols:
                med[cols] = np.repeat(df[cols].median(axis=1).values[:, None], len(cols), axis=1)
        out[f"{name}_indrel"] = df - med
        out[f"{name}_diff20"] = df - df.shift(20)
        out[f"{name}_z60"] = (df - df.rolling(60).mean()) / df.rolling(60).std()
    return out


def ic_check(factors, close, horizon=3):
    fwd = close.shift(-horizon) / close - 1
    res = []
    for name, df in factors.items():
        ics = []
        for d in df.index[::5]:
            if d not in fwd.index:
                continue
            x = df.loc[d]
            y = fwd.loc[d]
            m = x.notna() & y.notna()
            if m.sum() < 30:
                continue
            ics.append(x[m].corr(y[m], method="spearman"))
        if len(ics) < 20:
            continue
        s = pd.Series(ics).dropna()
        res.append({"factor": name, "ic_mean": round(float(s.mean()), 4),
                    "ic_std": round(float(s.std()), 4),
                    "icir": round(float(s.mean() / s.std()), 3) if s.std() else None,
                    "n": int(len(s))})
    return sorted(res, key=lambda x: -abs(x["ic_mean"]))


def main() -> int:
    m = load_panel()
    base = base_factors(m)
    ind = industry_map()
    allf = transforms(base, ind)
    print(f"[lab] 基础 {len(base)} × 变换 6 = {len(allf)} 个因子", flush=True)
    allf = {k: v.astype("float32") for k, v in allf.items()}
    pd.to_pickle(allf, OUT)
    ic = ic_check(allf, m["close"])
    IC_OUT.parent.mkdir(parents=True, exist_ok=True)
    IC_OUT.write_text(json.dumps({"n_factors": len(allf), "ic": ic},
                                 ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[lab] 写出 {OUT.relative_to(ROOT)}；IC 有效 {len(ic)} 个")
    for r in ic[:12]:
        print(f"  {r['factor']:24s} IC={r['ic_mean']:+.4f} ICIR={r['icir']} n={r['n']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
