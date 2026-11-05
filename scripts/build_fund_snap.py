# -*- coding: utf-8 -*-
"""构造 PIT「硬条件」快照：{date: {code: n_pass}}，n_pass ∈ 0..3。

三条基本面条件（**不含“价格在买区”** —— 那一条在回测里由成交机制自然内含：
挂单没成交就没有这笔交易，等价于已经要求价格到过买区）：

  B: ROE > 0 且 归母净利 > 0
  C: 经营活动现金流净额 > 0
  D: PE(TTM) 处于自身历史分位 < 50%

PIT 严格性：
  - 财务只用 `ann_date <= t` 的最新一期（绝不按 end_date，那会前视）；
  - PE 分位只用 **t 日及之前**的 pe_ttm 序列。
  ⚠️ 局限：本地行情窗口 20240102~20261023（约 2.6 年），达不到真三年；
     因此 D 实为「窗口内分位」，与线上的「三年分位」不完全同口径，须在结论里注明。
"""
import bisect
import pickle
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

FUND = ROOT / "data" / "fund"
CACHE = ROOT / "data" / "backtest" / "cache"

# ---------- 1. 财务 PIT 索引 ----------
fin = pickle.loads((FUND / "fina.pkl").read_bytes())
inc = pickle.loads((FUND / "income.pkl").read_bytes())
cfl = pickle.loads((FUND / "cashflow.pkl").read_bytes())


def _merge(parts, col):
    """{period: DataFrame} → {code: [(ann_date, value)]}（按 ann_date 排序）"""
    out = defaultdict(list)
    for p, df in parts.items():
        for r in df.itertuples(index=False):
            ad = str(getattr(r, "ann_date") or "")
            if len(ad) != 8:
                continue
            v = getattr(r, col, None)
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if v == v:
                out[str(r.ts_code)].append((ad, v))
    for k in out:
        out[k].sort()
    return out


roe_m = _merge(fin, "roe")
np_m = _merge(inc, "n_income_attr_p")
cf_m = _merge(cfl, "n_cashflow_act")
print(f"[1] 财务索引 roe={len(roe_m)} np={len(np_m)} cf={len(cf_m)} 只", flush=True)


def _lookup(m, code, date):
    """取 ann_date <= date 的最新值；无则 None。"""
    lst = m.get(code)
    if not lst:
        return None
    i = bisect.bisect_right([x[0] for x in lst], date) - 1
    return lst[i][1] if i >= 0 else None


# ---------- 2. PE 序列（用于分位） ----------
alt = pickle.loads(
    sorted(CACHE.glob("alt_2024*.pkl"))[-1].read_bytes())
cols = alt["cols"]
pi = cols.index("pe_ttm")
pe_by_code = defaultdict(list)      # code -> [(date, pe)]
for d, per in alt["rows"].items():
    for code, vals in per.items():
        try:
            v = float(vals[pi])
        except (TypeError, ValueError, IndexError):
            continue
        if v > 0:
            pe_by_code[code].append((d, v))
for c in pe_by_code:
    pe_by_code[c].sort()
print(f"[2] PE 序列 {len(pe_by_code)} 只", flush=True)


def _pe_pct(code, date):
    """t 日 pe_ttm 在「t 及之前」序列中的分位（0~100）；样本 <120 天则不判。"""
    lst = pe_by_code.get(code)
    if not lst:
        return None
    i = bisect.bisect_right([x[0] for x in lst], date) - 1
    if i < 119:
        return None
    cur = lst[i][1]
    hist = [x[1] for x in lst[:i + 1]]
    less = sum(1 for v in hist if v < cur)
    return less / len(hist) * 100


# ---------- 3. 逐日构造 ----------
mk = pickle.loads(sorted(CACHE.glob("marketx_2024*.pkl"))[-1].read_bytes())
dates = sorted(mk)
snap = {}
tot = 0
for d in dates:
    row = {}
    for code in mk[d]:
        b = _lookup(roe_m, code, d)
        n = _lookup(np_m, code, d)
        c = _lookup(cf_m, code, d)
        if b is None or n is None or c is None:
            continue                     # 缺财务 ⇒ 不给分（保守：不计入通过）
        k = 0
        if b > 0 and n > 0:
            k += 1
        if c > 0:
            k += 1
        p = _pe_pct(code, d)
        if p is not None and p < 50:
            k += 1
        row[code] = k
    snap[d] = row
    tot += len(row)
    if len(snap) % 150 == 0:
        print(f"    {d} 累计 {tot} 条", flush=True)

(FUND / "npass.pkl").write_bytes(pickle.dumps(snap))
print(f"\n[done] {len(snap)} 个交易日 / {tot} 条 → data/fund/npass.pkl", flush=True)
# 分布抽样
import statistics  # noqa: E402
last = snap[dates[-1]]
dist = defaultdict(int)
for v in last.values():
    dist[v] += 1
print("  最新交易日 n_pass 分布:", dict(sorted(dist.items())), flush=True)
