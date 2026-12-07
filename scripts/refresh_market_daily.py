#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""增量刷新全市场日线缓存（marketx），只补最近缺失的交易日。

产出：data/backtest/cache/marketx_<原起点>_<新终点>.pkl（与 extend_history 同结构）
用法：python scripts/refresh_market_daily.py [--days 5]
"""
from __future__ import annotations
import argparse, pickle, sys, time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data" / "backtest" / "cache"




def _publish_live(start_s: str, end_s: str) -> None:
    """把最新 canonical/raw 同步为 marketx_live.pkl / marketx_live_raw.pkl（生产读入口）。

    ★ 2026-12-07 修：此前只写日期快照，不更新 live ⇒ pick/exit/nav 仍读旧日（12-04），
      首日真实数据刷新时出现「快照 20261207、生产还是 20261204」的分叉。
    """
    from datahub.pickle_io import write_pickle
    canon = CACHE / f"marketx_{start_s}_{end_s}.pkl"
    raw = CACHE / f"marketx_raw_{start_s}_{end_s}.pkl"
    if canon.exists():
        write_pickle(CACHE / "marketx_live.pkl", pickle.loads(canon.read_bytes()))
    if raw.exists():
        write_pickle(CACHE / "marketx_live_raw.pkl", pickle.loads(raw.read_bytes()))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=10, help="最多补多少个自然日")
    a = ap.parse_args()
    files = sorted(CACHE.glob("marketx_raw_20220104_*.pkl"))
    if not files:
        print("找不到 marketx 缓存", file=sys.stderr)
        return 2
    src = files[-1]
    # ★ 2026-12-06 修：src 可能是 `marketx_raw_20220104_20261204.pkl`，
    #   用 split("_") 会把 start/end 解析成 "raw"/"20220104" ⇒ 误补 1192 天。
    #   统一按文件名末尾两个 8 位日期解析。
    import re
    _m = re.search(r"(\d{8})_(\d{8})$", src.stem)
    if not _m:
        print(f"缓存文件名无法解析日期：{src.name}", file=sys.stderr)
        return 2
    start_s, end_s = _m.group(1), _m.group(2)
    mkt = {str(k): v for k, v in pickle.loads(src.read_bytes()).items()}
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    today = datetime.now().strftime("%Y%m%d")
    cal = pro.trade_cal(exchange="SSE", start_date=end_s, end_date=today)
    opens = sorted(str(r["cal_date"]) for _, r in cal.iterrows() if int(r["is_open"]) == 1)
    # 只补「已完成」的交易日：收盘后（16:00 起）当天也算完成，否则跳过当天
    from datetime import datetime as _dt
    _incl_today = _dt.now().hour >= 16
    missing = [d for d in opens if end_s < d and (d <= today if _incl_today else d < today)]
    if not missing:
        canon = CACHE / f"marketx_{start_s}_{end_s}.pkl"
        if not canon.exists() or canon.stat().st_mtime_ns < src.stat().st_mtime_ns:
            from scripts.build_qfq_cache import build
            build(src, canon, refresh_factors=True)
        _publish_live(start_s, end_s)
        print(f"[market] 已是最新（{end_s}），无需刷新（live 已同步）")
        return 0
    print(f"[market] 补 {len(missing)} 天：{missing[0]}..{missing[-1]}", flush=True)
    added = 0
    for d in missing:
        try:
            dl = pro.daily(trade_date=d)
            bs = pro.daily_basic(trade_date=d, fields="ts_code,turnover_rate,circ_mv")
            time.sleep(0.12)
        except Exception as e:  # noqa: BLE001
            print(f"  {d} 失败 {type(e).__name__}", flush=True)
            continue
        if dl is None or dl.empty or bs is None or bs.empty:
            continue
        row = {}
        for _, r in dl.iterrows():
            row[str(r["ts_code"])] = {
                "open": float(r["open"]), "high": float(r["high"]), "low": float(r["low"]),
                "close": float(r["close"]), "pre_close": float(r["pre_close"]),
                "pct_chg": float(r["pct_chg"]), "amount": float(r["amount"]),
                "vol": float(r["vol"]),
            }
        if bs is not None and len(bs):
            for _, r in bs.iterrows():
                c = str(r["ts_code"])
                if c in row:
                    row[c]["turnover_rate"] = float(r.get("turnover_rate") or 0)
                    row[c]["circ_mv"] = float(r.get("circ_mv") or 0)
        mkt[d] = row
        added += 1
    if added != len(missing):
        print("[market] 日线或换手率仍有缺日，补齐后再发布", file=sys.stderr)
        return 3
    new_end = max(mkt)
    # QFQ: 原始数据写 raw 母版，再生成前复权 canonical（最新价保持真实）
    raw_out = CACHE / f"marketx_raw_{start_s}_{new_end}.pkl"
    from datahub.pickle_io import write_pickle
    write_pickle(raw_out, mkt)
    canon = CACHE / f"marketx_{start_s}_{new_end}.pkl"
    from scripts.build_qfq_cache import build
    build(raw_out, canon, refresh_factors=True)
    print(f"[market] +{added} 天 → raw={raw_out.name} / canonical={canon.name}（前复权，{len(mkt)} 天）", flush=True)
    _publish_live(start_s, new_end)
    print(f"[market] live 已同步 → marketx_live.pkl（{new_end}）", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
