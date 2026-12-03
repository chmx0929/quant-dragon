# -*- coding: utf-8 -*-
"""拉取 Tushare 因子库的月度截面（factor_value），供模型对比与组合回测。

背景
----
`factor_list` 需要单独开通「因子库」权限（本账号无），但 `factor_value` 的
5000 积分试用可用。因此本脚本按**文档明确列出的因子名**构建 37 个因子
（9 大类），不冒充「272 个全量清单」。

采样设计
--------
- **月度截面**：每月最后一个交易日，而不是逐日。理由：单次返回上限 6000 行，
  逐日 × 37 因子 = 4 万+ 次调用；月度 47 期 × 37 = 1,739 次，能在一轮内跑完，
  且与「月度调仓」组合一致。
- 固定股票池：`stock_basic` 全部 L/D/P，矩阵按代码对齐；后续按上市日期、
  ST、流动性在回测层过滤。
- 数值原样保存（因子库已做标准化/去极值的不再二次处理），回测层统一做
  横截面 rank 变换。

产物
----
`data/backtest/cache/ts_factor_panel_<start>_<end>.pkl`
    {"dates", "codes", "factors", "mat"(D,C,F) float32,
     "names", "list_date", "delist_date", "market"}
`...pkl.vintage` 记录接口、因子数、调用次数、抓取时间。
"""
from __future__ import annotations

import json
import os
import pickle
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data" / "backtest" / "cache"
PARTIAL = Path(os.environ.get("TS_FACTOR_PARTIAL", str(CACHE / "ts_factor_partial.pkl")))
#: 每次接口原始返回落盘；矩阵坏了可从 raw 重建，不再依赖单一 pkl。
RAW = Path(os.environ.get("TS_FACTOR_RAW", str(ROOT / "data" / "factors" / "raw")))
RAW.mkdir(parents=True, exist_ok=True)


def _save_partial(mat, done, dates, codes, facs, meta) -> bool:
    """保存断点，但**禁止用更少进度覆盖已有断点**。

    2026-11-13 事故：旧断点 dates=48 / mat=47，被误判为形状不一致后从 0 开始，
    随后限额触发，用 59 个组合覆盖了 1,600 个组合。这里加硬闸门。
    """
    if PARTIAL.exists():
        try:
            old = pickle.loads(PARTIAL.read_bytes())
            incompatible = (old.get("codes") != codes or old.get("factors") != facs)
            if incompatible:
                print("[tsf] ⚠ 旧断点股票池/因子已变化，旧进度不可复用；允许重建",
                      file=sys.stderr)
            elif len(old.get("done") or []) > len(done):
                print(f"[tsf] ⚠ 拒绝写入更少断点：现有 {len(old.get('done') or [])} "
                      f"> 本次 {len(done)}（保留旧文件）", file=sys.stderr)
                return False
        except (OSError, EOFError, pickle.UnpicklingError, ValueError) as e:
            print(f"[tsf] ⚠ 旧断点不可读，忽略旧进度（{type(e).__name__}）",
                  file=sys.stderr)
    PARTIAL.write_bytes(pickle.dumps({
        "mat": mat, "done": sorted(done), "dates": dates,
        "codes": codes, "factors": facs, **meta}))
    return True

#: 37 个因子：全部来自 Tushare 文档示例，并已逐个用 factor_value 实测非空。
FACTORS: dict[str, str] = {
    "alpha101_1": "Alpha101", "alpha101_2": "Alpha101", "alpha101_5": "Alpha101",
    "alpha101_10": "Alpha101", "alpha101_20": "Alpha101",
    "yoy_net_profit": "Growth", "yoy_roe": "Growth", "peg_252d": "Growth",
    "asset_growth_qoq": "Growth",
    "avg_turnover_5d": "Liquidity", "avg_turnover_20d": "Liquidity",
    "turnover_ma_20d": "Liquidity",
    "return_5d": "Momentum", "return_21d": "Momentum", "return_63d": "Momentum",
    "return_252d": "Momentum", "MACD": "Momentum", "rsi": "Momentum", "rsrs": "Momentum",
    "roe_ttm": "Quality", "roa_ttm": "Quality", "debt_asset_ratio": "Quality",
    "gpm_ttm": "Quality", "quality_composite": "Quality",
    "small_cap_reversal_21d": "Reversal", "price_dist": "Reversal",
    "sharpe_60d": "Risk", "beta_60d_000300": "Risk", "return_std_21d": "Risk",
    "high_low_21d": "Risk",
    "float_size": "Size", "size": "Size", "nl_size": "Size",
    "earnings_to_price": "Value", "book_to_market": "Value",
    "fcf_to_market": "Value", "dividend_yield_3y_avg": "Value",
}


def audit() -> int:
    """离线审计：完成度、raw 覆盖、缺失组合；不联网。"""
    if not PARTIAL.exists():
        finals = sorted(CACHE.glob("ts_factor_panel_*.pkl"), key=lambda p: p.stat().st_mtime)
        if not finals:
            print(json.dumps({"error": "无断点，也无最终 panel"}, ensure_ascii=False))
            return 2
        final = finals[-1]
        part = pickle.loads(final.read_bytes())
        dates = [str(x) for x in part.get("dates") or []]
        facs = list(part.get("factors") or [])
        codes = list(part.get("codes") or [])
        expected = len(dates) * len(facs)
        out = {"dates": len(dates), "factors": len(facs), "expected": expected,
               "done": expected, "coverage": 1.0,
               "raw_files": len({p.stem for p in RAW.glob("*.parquet")} | {p.stem for p in RAW.glob("*.pkl")}),
               "missing": 0, "missing_sample": [], "panel_ready": True,
               "panel": final.name, "shape": list(part["mat"].shape),
               "codes": len(codes), "start": dates[0] if dates else "",
               "end": dates[-1] if dates else ""}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    part = pickle.loads(PARTIAL.read_bytes())
    dates = [str(x) for x in part.get("dates") or []]
    facs = list(part.get("factors") or [])
    done = {tuple(x) for x in part.get("done") or []}
    expected = len(dates) * len(facs)
    raw = {p.stem for p in RAW.glob("*.parquet")}
    raw |= {p.stem for p in RAW.glob("*.pkl")}
    missing = [(d, f) for d_i, d in enumerate(dates) for f in facs
               if (d_i, facs.index(f)) not in done]
    out = {
        "dates": len(dates), "factors": len(facs), "expected": expected,
        "done": len(done), "coverage": round(len(done) / expected, 4) if expected else 0,
        "raw_files": len(raw), "missing": len(missing),
        "missing_sample": [f"{d}_{f}" for d, f in missing[:10]],
        "panel_ready": len(done) >= expected and expected > 0,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["coverage"] >= 0.95 else 1


def month_ends(pro, start: str, end: str) -> list[str]:
    """区间内每个自然月的**最后一个交易日**（按升序）。

    ★ 2026-11-14：旧写法在循环体里先 out.append(prev) 再 month, prev = m, d，
      prev 只在「上一轮」赋值。首个交易日因 month is None 短路而侥幸不炸，
      但静态检查（ruff F821）永远报未定义名，任何人把 month is not None 去掉
      就是一个 NameError。改为只维护 prev 一个状态，等价且可读。
    """
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    out: list[str] = []
    prev: str | None = None
    for d in days:
        if prev is not None and d[:6] != prev[:6]:
            out.append(prev)
        prev = d
    if prev is not None:
        out.append(prev)
    return out


def main() -> int:
    import argparse
    import scripts.backtest_plan_portfolio as B
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="默认 20221201")
    ap.add_argument("--end", default=None, help="默认最近已完成交易日")
    ap.add_argument("--sleep", type=float, default=0.12)
    ap.add_argument("--max-calls", type=int, default=950,
                    help="本次最多成功调用次数；到预算即保存断点退出")
    ap.add_argument("--probe", action="store_true", help="只探测一次额度，不抓取")
    ap.add_argument("--audit", action="store_true", help="离线审计完成度与 raw 覆盖")
    a = ap.parse_args()
    if a.audit:
        return audit()
    pro = B.TX._pro()
    if a.probe:
        try:
            df = pro.factor_value(trade_date=B.resolve_trade_date(None)[0],
                                  factor_name="MACD")
            print(f"[probe] OK rows={len(df)}", file=sys.stderr)
            return 0
        except Exception as e:  # noqa: BLE001
            print(f"[probe] FAIL {str(e)[:120]}", file=sys.stderr)
            return 2

    frames = [pro.stock_basic(exchange="", list_status=st,
                              fields="ts_code,name,list_date,market")
              for st in ("L", "D", "P")]
    basic = pd.concat(frames, ignore_index=True).drop_duplicates(
        "ts_code").reset_index(drop=True)
    codes = [str(c) for c in basic["ts_code"]]
    ci = {c: i for i, c in enumerate(codes)}
    meta = {
        "names": {str(r["ts_code"]): str(r["name"]) for _, r in basic.iterrows()},
        "list_date": {str(r["ts_code"]): str(r["list_date"]) for _, r in basic.iterrows()},
        "market": {str(r["ts_code"]): str(r["market"]) for _, r in basic.iterrows()},
    }
    print(f"[tsf] 股票池 {len(codes)} 只", file=sys.stderr)

    # 月度面板只取**已完成月份**：今天所在月还没走完，不能把 11-13 当成月末尾。
    # 默认 = 上一个自然月的最后一天（再由 month_ends 落到该月最后交易日）。
    _last_month_end = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y%m%d")
    end = a.end or _last_month_end
    start = a.start or "20221201"
    dates = month_ends(pro, start, end)
    facs = list(FACTORS)
    print(f"[tsf] {len(dates)} 个月末 × {len(facs)} 因子 = {len(dates) * len(facs)} 次调用",
          file=sys.stderr)

    mat = np.full((len(dates), len(codes), len(facs)), np.nan, dtype=np.float32)
    done: set[tuple[int, int]] = set()
    if PARTIAL.exists():
        try:
            part = pickle.loads(PARTIAL.read_bytes())
            old_mat = part["mat"]
            old_dates = [str(x) for x in part.get("dates") or []]
            old_done = {tuple(x) for x in part.get("done") or []}
            n_old = min(len(old_dates), old_mat.shape[0])
            if (part.get("codes") == codes and part.get("factors") == facs
                    and n_old > 0):
                old_dates, old_mat = old_dates[:n_old], old_mat[:n_old]
                # ★ 2026-11-13：断点可能来自“把今天当月末”的旧窗口（dates 48 / mat 47）。
                #   按日期字符串重新对齐，禁止直接用旧 mat 的层号索引新 dates。
                old_pos = {d: i for i, d in enumerate(old_dates)}
                new_pos = {d: i for i, d in enumerate(dates)}
                mat = np.full((len(dates), len(codes), len(facs)), np.nan,
                              dtype=np.float32)
                for d, i_old in old_pos.items():
                    if d in new_pos:
                        mat[new_pos[d]] = old_mat[i_old]
                done = {(new_pos[old_dates[di]], fi) for di, fi in old_done
                        if di < len(old_dates) and old_dates[di] in new_pos}
                print(f"[tsf] 续跑：已完成 {len(done)} 个 (日,因子)"
                      f"（旧窗口 {len(old_dates)} 日 → 新 {len(dates)} 日）",
                      file=sys.stderr)
            else:
                print("[tsf] 断点股票池/因子/日期形状不一致 ⇒ 丢弃旧断点",
                      file=sys.stderr)
        except (OSError, EOFError, pickle.UnpicklingError, KeyError, ValueError):
            done = set()

    todo_n = len(dates) * len(facs) - len(done)
    print(f"[tsf] 剩余 {todo_n} 次调用；本次预算 {a.max_calls} 次", file=sys.stderr)
    calls = 0
    for di, day in enumerate(dates):
        for fi, fac in enumerate(facs):
            if (di, fi) in done:
                continue
            raw_path = RAW / f"{day}_{fac}.parquet"
            df = None
            if raw_path.exists():
                try:
                    df = pd.read_parquet(raw_path)
                except (OSError, ValueError, ImportError) as e:
                    print(f"[tsf] ⚠ 原始文件不可读 {raw_path.name}（{type(e).__name__}），回退接口",
                          file=sys.stderr)
            if df is None:
                try:
                    df = pro.factor_value(trade_date=day, factor_name=fac)
                except Exception as e:  # noqa: BLE001
                    msg = str(e)
                    if "频率超限" in msg or "每天" in msg:
                        print(f"[tsf] 触发日限额，保存断点后退出：{msg[:80]}", file=sys.stderr)
                        _save_partial(mat, done, dates, codes, facs, meta)
                        return 3
                    print(f"[tsf] {day} {fac} 失败 {type(e).__name__}: {msg[:60]}",
                          file=sys.stderr)
                    time.sleep(1.0)
                    continue
                # 原始响应落盘：parquet 失败则退 pickle，绝不让“矩阵算错”连带丢数据。
                try:
                    df.to_parquet(raw_path, index=False)
                except (OSError, ValueError, ImportError) as e:
                    print(f"[tsf] ⚠ parquet 写入失败 {raw_path.name}"
                          f"（{type(e).__name__}），改存 pickle", file=sys.stderr)
                    df.to_pickle(raw_path.with_suffix(".pkl"))
            if len(df) >= 6000:
                print(f"[tsf] ⚠ {day} {fac} 返回 {len(df)} 行，可能被 6000 上限截断",
                      file=sys.stderr)
            for _, r in df.iterrows():
                j = ci.get(str(r["ts_code"]))
                if j is None:
                    continue
                v = r["factor_value"]
                try:
                    x = float(v)
                    if np.isfinite(x):
                        mat[di, j, fi] = x
                except (TypeError, ValueError):
                    continue
            done.add((di, fi))
            calls += 1
            if calls >= a.max_calls:
                _save_partial(mat, done, dates, codes, facs, meta)
                print(f"[tsf] 达到本次预算 {a.max_calls} 次，保存断点退出", file=sys.stderr)
                return 0
            if calls % 200 == 0:
                _save_partial(mat, done, dates, codes, facs, meta)
                print(f"[tsf] {calls} 次调用，进度 {len(done)}/{len(dates) * len(facs)}",
                      file=sys.stderr)
            time.sleep(0.08)

    out = CACHE / f"ts_factor_panel_{start}_{end}.pkl"
    out.write_bytes(pickle.dumps({
        "dates": dates, "codes": codes, "factors": facs, "mat": mat,
        **meta, "source": "tushare factor_value",
    }))
    vintage = {"source": "tushare factor_value", "factors": len(facs),
               "dates": len(dates), "codes": len(codes), "calls": len(done),
               "start": dates[0], "end": dates[-1],
               "fetched_at": datetime.now().isoformat(timespec="seconds")}
    out.with_suffix(out.suffix + ".vintage").write_text(
        json.dumps(vintage, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[tsf] 已保存 {out.name}：{mat.shape}", file=sys.stderr)
    PARTIAL.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
