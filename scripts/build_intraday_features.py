#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 1 分钟线提取「每日日内特征」表（边拉边降维，不保留原始分钟数据）。

为什么这么设计
--------------
`stk_mins(1min)` 单次上限 **8000 行 ≈ 33 个交易日**，2.75 年 × 300 只需 6000 次调用、
原始数据约 2 亿行 —— 既拉不动也存不下。
因此：**拉一段 → 立刻聚合成「每股票×每日 8 个特征」→ 丢弃原始 bar**。
最终产物只有 150 × 400 ≈ 6 万行 × 10 列（约 5 MB），后续检验随便跑。

提取的特征（都是日线 OHLCV **拿不到**的信息）
--------------------------------------------
  vwap_dev        收盘 / 全日 VWAP − 1        → 尾盘相对均价强弱（资金成本线上方运行）
  late_vol_share  14:00–15:00 成交量占比       → 尾盘资金介入强度（A 股经典「尾盘偷袭」）
  early_ret       10:00 收盘 / 09:30 开盘 − 1  → 早盘方向
  late_ret        15:00 收盘 / 14:00 收盘 − 1  → 尾盘 1 小时涨跌
  close_pos       (close − low) / (high − low) → 收盘在日内区间位置
  n_pulse         分钟收益 > 1% 的分钟数        → 脉冲次数（异动密度）
  rv_intraday     分钟收益平方和开方（已实现波动）→ 比日线 ATR 更细的波动率
  amt_concn       成交额最大 10 分钟 / 全日成交额 → 资金集中度

口径
----
  · `stk_mins` 的 **vol 单位 = 股、amount 单位 = 元**（与 daily 的手/千元不同）。
  · VWAP = Σamount / Σvol（元/股）。
  · 只保留有完整交易日的记录（分钟数 ≥ 200）。
"""
import os
import pickle
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "data", "backtest", "cache")
OUT = os.path.join(CACHE, "intraday_features_1min.pkl")
M30_POOL = os.path.join(CACHE, "mins30_pool.pkl")

sys.path.insert(0, ROOT)
import datahub.rate_limit as rl  # noqa: E402

START, END = "2025-01-02", "2026-10-21"     # 约 400 个交易日
N_STOCK = 150                                # 与 30min 实验同源池的子集
CHUNK_DAYS = 45                              # 每批天数（约 33 个交易日 = 8000 行，用满单次上限）


def pick_codes():
    """取 30min 池的前 N 只（确定性：按代码排序），保证与上一轮实验同源。"""
    with open(M30_POOL, "rb") as f:
        pool = pickle.load(f)
    return sorted(pool.keys())[:N_STOCK]


def day_features(bars):
    """单日分钟 bar → 8 个特征。bars: list[(hhmm, open, high, low, close, vol, amount)]"""
    if len(bars) < 200:
        return None
    bars.sort(key=lambda x: x[0])
    vol_sum = sum(b[5] for b in bars) or 1
    amt_sum = sum(b[6] for b in bars) or 1
    vwap = amt_sum / vol_sum                      # 元/股
    close = bars[-1][4]
    day_high = max(b[2] for b in bars)
    day_low = min(b[3] for b in bars)
    day_open = bars[0][1]

    # 尾盘（14:00–15:00）量占比
    late_vol = sum(b[5] for b in bars if b[0] >= "14:00") or 0
    # 早盘（09:30–10:00）
    am_bars = [b for b in bars if b[0] <= "10:00"]
    early_close = am_bars[-1][4] if am_bars else day_open
    # 14:00 收盘
    pre_late = [b for b in bars if b[0] <= "14:00"]
    p14 = pre_late[-1][4] if pre_late else day_open
    # 分钟收益
    rets = []
    prev = bars[0][1]
    for b in bars:
        c = b[4]
        if prev:
            rets.append(c / prev - 1)
        prev = c
    n_pulse = sum(1 for r in rets if r > 0.01)
    rv = (sum(r * r for r in rets) ** 0.5) * 100   # 百分数
    # 资金集中度
    top10 = sorted((b[6] for b in bars), reverse=True)[:10]
    amt_concn = sum(top10) / amt_sum
    rng = (day_high - day_low)
    return {
        "vwap_dev": round(close / vwap - 1, 5) if vwap else None,
        "late_vol_share": round(late_vol / vol_sum, 4),
        "early_ret": round(early_close / day_open - 1, 5) if day_open else None,
        "late_ret": round(close / p14 - 1, 5) if p14 else None,
        "close_pos": round((close - day_low) / rng, 4) if rng > 0 else None,
        "n_pulse": n_pulse,
        "rv_intraday": round(rv, 4),
        "amt_concn": round(amt_concn, 4),
    }


def main():
    # ★ 临时放宽分钟线限流（默认 60/分钟保守值；补数场景 120 实测未触发超限报错）
    try:
        rl._PER_INTERFACE["stk_mins"] = 120
        print("[rate] stk_mins 限流临时设为 120 次/分钟", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[rate] 放宽失败，沿用默认：{e}", flush=True)

    codes = pick_codes()
    print(f"[1min] {len(codes)} 只 × {START}~{END}", flush=True)
    pro = rl.get_pro()

    rows = []          # (code, date, feat...)
    done = set()
    if os.path.exists(OUT):          # ★ 断点续跑：已完成的股票跳过
        try:
            with open(OUT, "rb") as f:
                prev = pickle.load(f)
            rows = [(r["ts_code"], r["trade_date"],
                     {k: r.get(k) for k in prev["features"]}) for r in prev["rows"]]
            done = {r[0] for r in rows}
            print(f"[resume] 已有 {len(done)} 只 / {len(rows):,} 行，续跑", flush=True)
        except Exception:
            rows, done = [], set()
    t0 = time.time()
    d0 = datetime.strptime(START, "%Y-%m-%d")
    d1 = datetime.strptime(END, "%Y-%m-%d")
    total_calls = 0

    feat_keys_all = ["vwap_dev", "late_vol_share", "early_ret", "late_ret",
                     "close_pos", "n_pulse", "rv_intraday", "amt_concn"]

    def _flush():
        tbl = []
        for code, d, ft in rows:
            rec = {"ts_code": code, "trade_date": d}
            rec.update({k: ft.get(k) for k in feat_keys_all})
            tbl.append(rec)
        with open(OUT, "wb") as f:
            pickle.dump({"rows": tbl, "features": feat_keys_all,
                         "window": [START, END], "n_codes": len(codes),
                         "calls": total_calls,
                         "generated_at": datetime.now().isoformat(timespec="seconds")}, f)

    for ci, code in enumerate(codes, 1):
        if code in done:
            continue
        cur = d0
        n_days = 0
        while cur <= d1:
            seg_end = min(cur + timedelta(days=CHUNK_DAYS), d1)
            try:
                df = pro.stk_mins(ts_code=code, freq="1min",
                                  start_date=cur.strftime("%Y-%m-%d 09:00:00"),
                                  end_date=seg_end.strftime("%Y-%m-%d 15:00:00"))
                total_calls += 1
                if df is not None and len(df):
                    by_day = defaultdict(list)
                    for r in df.to_dict(orient="records"):
                        tt = str(r["trade_time"])
                        by_day[tt[:10]].append((tt[11:16], r["open"], r["high"],
                                                r["low"], r["close"], r["vol"], r["amount"]))
                    for d, bars in by_day.items():
                        ft = day_features(bars)
                        if ft:
                            rows.append((code, d.replace("-", ""), ft))
                            n_days += 1
            except Exception as e:  # noqa: BLE001
                print(f"  ! {code} {cur.date()} {str(e)[:60]}", flush=True)
            cur = seg_end + timedelta(days=1)
        _flush()          # ★ 每只完成即落盘（中断可续）
        if ci % 10 == 0:
            print(f"  {ci}/{len(codes)}  {code}  {n_days} 天  累计 {len(rows):,} 行  "
                  f"{time.time() - t0:.0f}s", flush=True)

    # 展开成扁平表
    feat_keys = ["vwap_dev", "late_vol_share", "early_ret", "late_ret",
                 "close_pos", "n_pulse", "rv_intraday", "amt_concn"]
    table = []
    for code, d, ft in rows:
        rec = {"ts_code": code, "trade_date": d}
        rec.update({k: ft.get(k) for k in feat_keys})
        table.append(rec)

    with open(OUT, "wb") as f:
        pickle.dump({"rows": table, "features": feat_keys,
                     "window": [START, END], "n_codes": len(codes),
                     "calls": total_calls,
                     "generated_at": datetime.now().isoformat(timespec="seconds")}, f)
    print(f"\n[1min] 完成：{len(table):,} 行 × {len(feat_keys)} 特征，"
          f"{len(codes)} 只，调用 {total_calls} 次，耗时 {time.time() - t0:.0f}s", flush=True)
    print(f"[1min] → {OUT}", flush=True)

    # 覆盖率体检
    per = defaultdict(int)
    for r in table:
        per[r["ts_code"]] += 1
    cnts = sorted(per.values())
    print(f"[覆盖] 每股天数 中位 {cnts[len(cnts)//2]} / min {cnts[0]} / max {cnts[-1]}", flush=True)


if __name__ == "__main__":
    main()
