# -*- coding: utf-8 -*-
"""拉取 Tushare `stk_factor_pro` 技术因子（按日全市场，只保留候选股）。

为什么用它
----------
Tushare VIP 的 `stk_factor_pro` 一次返回全市场 5500+ 行、200+ 列，
含 MACD/KDJ/RSI/BOLL/CCI/DMI/OBV/VR/PSY/BIAS/ATR/MTM/ROC/WR 等成熟技术指标。
这些是机构技术面因子的常见来源，自己用日线重算容易与标准口径不一致。

存储策略
--------
按日拉取，只保留**回测候选股**（约 1500 只），存
`data/backtest/cache/stk_factor_panel.pkl`：
    {"dates": [...], "codes": [...], "cols": [...], "mat": float32[n_dates, n_codes, n_cols]}
约 646 × 1500 × 12 × 4 ≈ 46MB，可接受；不做全市场 200 列（会到 GB 级）。

用法：
    python scripts/fetch_stk_factor.py --start 20240102 --end 20261106
"""
from __future__ import annotations

import argparse
import pickle
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data" / "backtest" / "cache" / "stk_factor_panel.pkl"
# stk_factor_pro 的列名带 _bfq 后缀（不复权口径；技术指标本身与复权关系不大）
FIELDS = ["ts_code",
          "macd_bfq",
          "macd_dif_bfq",
          "macd_dea_bfq",
          "kdj_k_bfq",
          "kdj_d_bfq",
          "kdj_bfq",
          "rsi_bfq_6",
          "rsi_bfq_12",
          "rsi_bfq_24",
          "boll_upper_bfq",
          "boll_mid_bfq",
          "boll_lower_bfq",
          "cci_bfq",
          "dmi_adx_bfq",
          "dmi_adxr_bfq",
          "dmi_mdi_bfq",
          "dmi_pdi_bfq",
          "obv_bfq",
          "vr_bfq",
          "psy_bfq",
          "psyma_bfq",
          "bias1_bfq",
          "bias2_bfq",
          "bias3_bfq",
          "atr_bfq",
          "mtm_bfq",
          "mtmma_bfq",
          "roc_bfq",
          "maroc_bfq",
          "wr_bfq",
          "wr1_bfq",
          "asi_bfq",
          "asit_bfq",
          "bbi_bfq",
          "brar_ar_bfq",
          "brar_br_bfq",
          "cr_bfq",
          "dfma_dif_bfq",
          "dfma_difma_bfq",
          "dpo_bfq",
          "madpo_bfq",
          "emv_bfq",
          "maemv_bfq",
          "expma_12_bfq",
          "expma_50_bfq",
          "ktn_upper_bfq",
          "ktn_mid_bfq",
          "ktn_down_bfq",
          "mass_bfq",
          "ma_mass_bfq",
          "mfi_bfq",
          "taq_up_bfq",
          "taq_mid_bfq",
          "taq_down_bfq",
          "trix_bfq",
          "trma_bfq",
          "xsii_td1_bfq",
          "xsii_td2_bfq",
          "xsii_td3_bfq",
          "xsii_td4_bfq"]


def candidate_codes() -> list[str]:
    """取 PIT 主板股票池（3,487 只），保证题材池与全市场池都能用。

    ★ 2026-11-07 踩坑：最初只取题材池候选 1,446 只，导致 PIT 池 58 维实验里
      七成样本的技术因子是 NaN，结论无效。覆盖面必须按最大的池来。
    """
    import pickle
    meta = pickle.loads((ROOT / "data" / "backtest" / "cache" / "pit_stock_meta.pkl").read_bytes())
    codes = sorted((meta.get("stocks") or {}).keys())
    print(f"[sf] PIT 主板股票 {len(codes)} 只", flush=True)
    return codes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--sleep", type=float, default=0.25)
    a = ap.parse_args()
    import scripts.backtest_plan_portfolio as B
    if a.end is None:
        a.end, _ = B.resolve_trade_date(None)
    if a.start is None:
        caches = sorted(B.CACHE_DIR.glob("marketx_*.pkl"), key=lambda f: f.stem.split("_")[1])
        a.start = caches[0].stem.split("_")[1] if caches else a.end[:4] + "0101"
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=a.start, end_date=a.end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    codes = candidate_codes()
    cidx = {c: i for i, c in enumerate(codes)}
    cols = FIELDS[1:]
    mat = np.full((len(days), len(codes), len(cols)), np.nan, dtype=np.float32)
    from concurrent.futures import ThreadPoolExecutor

    def fetch(d):
        for _ in range(2):
            try:
                return d, pro.stk_factor_pro(trade_date=d, fields=",".join(FIELDS))
            except Exception as e:  # noqa: BLE001
                last = f"{type(e).__name__}: {str(e)[:80]}"
                time.sleep(0.6)
        print(f"  {d} 失败 {last}", flush=True)
        return d, None

    with ThreadPoolExecutor(max_workers=4) as ex:
        frames = dict(ex.map(fetch, days))
    for i, d in enumerate(days):
        df = frames.get(d)
        if df is None:
            continue
        # 向量化：先过滤候选股，再整块写入，避免 5572×14 次 Python 循环
        df = df[df["ts_code"].isin(cidx)]
        idx = df["ts_code"].map(cidx).to_numpy()
        block = df[cols].to_numpy(dtype=np.float32, na_value=np.nan)
        mat[i, idx, :] = block
        n = int(np.isfinite(block).sum())
        if i % 80 == 0 or i == len(days) - 1:
            print(f"  {i+1}/{len(days)} {d} 写入 {n}", flush=True)
    out = {"dates": days, "codes": codes, "cols": cols, "mat": mat,
           "source": "stk_factor_pro", "fetched_at": datetime.now().isoformat(timespec="seconds")}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_bytes(pickle.dumps(out))
    CACHE.with_suffix(".pkl.vintage").write_text(out["fetched_at"], encoding="utf-8")
    print(f"→ {CACHE.relative_to(ROOT)}（{mat.shape}，{mat.nbytes/1e6:.0f} MB）", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
