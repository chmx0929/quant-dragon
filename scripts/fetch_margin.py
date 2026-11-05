# -*- coding: utf-8 -*-
"""拉取融资融券明细（按日批量），供「去杠杆/爆仓风险」因子验证。

只取 `rzye`（融资余额）——用户假设的核心是「杠杆盘被强制平仓 → 加速下跌」，
对应指标就是**融资余额的快速下降**，不需要市值数据（避免额外依赖 circ_mv）。

产物：`data/margin/margin.pkl` = {date: {code: rzye(元)}}
"""
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from datahub.rate_limit import get_pro  # noqa: E402

OUT = ROOT / "data" / "margin"
OUT.mkdir(parents=True, exist_ok=True)

CACHE = ROOT / "data" / "backtest" / "cache"
mk = pickle.loads(sorted(CACHE.glob("marketx_2024*.pkl"))[-1].read_bytes())
days = sorted(mk)
print(f"[1] 交易日 {len(days)} 个（{days[0]}~{days[-1]}）", flush=True)

pro = get_pro()
out: dict[str, dict[str, float]] = {}
fails = 0
for i, d in enumerate(days, 1):
    try:
        m = pro.margin_detail(trade_date=d, fields="ts_code,rzye")
        if m is not None and len(m):
            out[d] = {str(r.ts_code): float(r.rzye)
                      for r in m.itertuples(index=False) if r.rzye}
    except Exception:  # noqa: BLE001
        fails += 1
    if i % 100 == 0:
        print(f"    {i}/{len(days)}  已收 {len(out)} 日  fail={fails}", flush=True)

(OUT / "margin.pkl").write_bytes(pickle.dumps(out))
print(f"\n[done] {len(out)} 个交易日 / fail={fails} → {OUT}", flush=True)
