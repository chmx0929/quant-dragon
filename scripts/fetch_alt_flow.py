# -*- coding: utf-8 -*-
"""拉取非量价数据：个股资金流(moneyflow) / 龙虎榜(top_list) / 大宗交易(block_trade)。

为什么需要（2026-11-04 研究结论）
  纯量价的 43 因子 + LambdaRank 已把"负 skill"修掉（胜率 43.6%→50.1%），
  但均值仍 -0.184%/天，与 0.20% 成本线差 0.38pp。要跨过这一步，需要**与量价正交**的信息源。
  资金流刻画"谁在买"（大单/小单），龙虎榜刻画"游资/机构是否参与"，大宗交易刻画"折溢价出货或吸筹"。

输出
  data/alt/flow_<YYYYMMDD>-<YYYYMMDD>.pkl
  {date: {code: {"lg": 大单净额/成交额, "elg": 特大单净额/成交额, "sm": 小单净额/成交额,
                 "lhb": 龙虎榜净买入/成交额 (无上榜则 0), "bt": 大宗均价/收盘价-1 (无则 nan)}}}
  增量：已有缓存的日期跳过。

用法
  python scripts/fetch_alt_flow.py                 # 全窗口
  python scripts/fetch_alt_flow.py --start 20250701
"""
from __future__ import annotations

import argparse
import pickle
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"
OUTDIR = ROOT / "data" / "alt"
#: 单日有效记录下限。Tushare 配额耗尽时 moneyflow 返回空表（不是报错），
#: 若不设闸门就会把当天写成 {}，下游特征整列变 NaN 且不可区分于「当天真的没数据」。
MIN_ROWS_PER_DAY = 100


def _latest_market_cache():
    """最新行情缓存（按文件名里的结束日排序，再按起始日取最早，保证是同一份全量）。"""
    best = None
    for p in (ROOT / "data" / "backtest" / "cache").glob("marketx_*.pkl"):
        parts = p.stem.split("_")
        if len(parts) != 3:
            continue
        key = (parts[2], parts[1])
        if best is None or key > best[0]:
            best = (key, p)
    return best[1] if best else None


def _latest_flow_panel():
    """已有的最新资金流面板（作为增量基线；写新结束日文件时也不丢历史）。"""
    best = None
    for p in OUTDIR.glob("flow_*.pkl"):
        parts = p.stem.split("_")
        if len(parts) != 2:
            continue
        key = (parts[1], parts[0])
        if best is None or key > best[0]:
            best = (key, p)
    return best[1] if best else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="默认取本地行情缓存的首日")
    ap.add_argument("--end", default=None, help="默认取本地行情缓存的末日")
    ap.add_argument("--sleep", type=float, default=0.12)
    ap.add_argument("--mkt", default=None,
                    help="行情缓存路径；默认用 20240102-20261027。补末端时传更新的缓存")
    a = ap.parse_args()
    OUTDIR.mkdir(parents=True, exist_ok=True)

    mkt_path = Path(a.mkt) if a.mkt else (_latest_market_cache() or MKT)
    if not mkt_path.exists():
        print(f"行情缓存不存在：{mkt_path}", file=sys.stderr)
        return 2
    mkt = pickle.load(open(mkt_path, "rb"))
    _ds = sorted(mkt)
    a.start = a.start or _ds[0]
    a.end = a.end or _ds[-1]
    days = [d for d in _ds if a.start <= d <= a.end]
    out_fp = OUTDIR / f"flow_{a.start}-{a.end}.pkl"

    # 增量基线：优先同窗口文件；否则用最新的历史面板（避免换结束日就把 700 天重拉一遍）。
    cache: dict = {}
    base = out_fp if out_fp.exists() else _latest_flow_panel()
    if base is not None and base.exists() and base != out_fp:
        try:
            cache = pickle.loads(base.read_bytes())
            print(f"增量基线：{base.name}（{len(cache)} 天）", flush=True)
        except Exception:  # noqa: BLE001
            cache = {}
    elif out_fp.exists():
        try:
            cache = pickle.loads(out_fp.read_bytes())
        except Exception:  # noqa: BLE001
            cache = {}
    todo = [d for d in days if d not in cache]
    print(f"总 {len(days)} 天，已有 {len(cache)}，待拉 {len(todo)}", flush=True)
    if not todo:
        print("无需更新")
        return 0

    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    t0 = time.time()
    skipped: list = []
    for i, d in enumerate(todo, 1):
        rec: dict[str, dict] = {}
        amt_map = {c: float(b.get("amount") or 0) * 1000.0     # 千元 → 元
                   for c, b in (mkt.get(d) or {}).items()}
        close_map = {c: float(b.get("close") or 0) for c, b in (mkt.get(d) or {}).items()}
        # ① 资金流
        try:
            mf = pro.moneyflow(trade_date=d)
            for _, r in mf.iterrows():
                c = str(r["ts_code"])
                amt = amt_map.get(c) or 0.0
                if amt <= 0:
                    continue
                lg = float(r.get("buy_lg_amount") or 0) - float(r.get("sell_lg_amount") or 0)
                elg = float(r.get("buy_elg_amount") or 0) - float(r.get("sell_elg_amount") or 0)
                sm = float(r.get("buy_sm_amount") or 0) - float(r.get("sell_sm_amount") or 0)
                rec.setdefault(c, {})["lg"] = (lg * 1e4) / amt     # 万元 → 元
                rec[c]["elg"] = (elg * 1e4) / amt
                rec[c]["sm"] = (sm * 1e4) / amt
        except Exception as e:  # noqa: BLE001
            print(f"  {d} moneyflow 失败 {type(e).__name__}", flush=True)
        # ② 龙虎榜
        try:
            tl = pro.top_list(trade_date=d)
            for _, r in tl.iterrows():
                c = str(r["ts_code"])
                amt = amt_map.get(c) or 0.0
                net = float(r.get("net_amount") or 0)
                if amt > 0:
                    rec.setdefault(c, {})
                    rec[c]["lhb"] = rec[c].get("lhb", 0.0) + net / amt
        except Exception as _e:  # noqa: BLE001
            print(f"  {d} top_list 失败 {type(_e).__name__}", flush=True)
        # ③ 大宗交易（按票聚合均价相对收盘的折溢价）
        try:
            bt = pro.block_trade(trade_date=d)
            agg: dict[str, list] = {}
            for _, r in bt.iterrows():
                c = str(r["ts_code"])
                p, v = float(r.get("price") or 0), float(r.get("vol") or 0)
                if p > 0 and v > 0:
                    agg.setdefault(c, []).append((p, v))
            for c, lst in agg.items():
                vv = sum(v for _p, v in lst)
                if vv <= 0:
                    continue
                avg = sum(p * v for p, v in lst) / vv
                cl = close_map.get(c) or 0
                if cl > 0:
                    rec.setdefault(c, {})["bt"] = avg / cl - 1
        except Exception as _e:  # noqa: BLE001
            print(f"  {d} block_trade 失败 {type(_e).__name__}", flush=True)
        # ★ 2026-11-26 闸门：配额耗尽时上面三个接口都返回空表（不抛错），
        #   直接写入会把当天特征写成"全市场无资金流"且无法与真实缺失区分。
        #   记录数不足 MIN_ROWS_PER_DAY 就**跳过该日**（保留旧缓存/留待下次重拉）。
        if len(rec) < MIN_ROWS_PER_DAY:
            skipped.append((d, len(rec)))
            print(f"  {d} 仅 {len(rec)} 条 < {MIN_ROWS_PER_DAY}，判定为数据缺失，跳过", flush=True)
            continue
        cache[d] = rec
        time.sleep(a.sleep)
        if i % 25 == 0 or i == len(todo):
            el = time.time() - t0
            print(f"  {i}/{len(todo)}  已用 {el:.0f}s  预计剩余 {el/i*(len(todo)-i):.0f}s", flush=True)
            out_fp.write_bytes(pickle.dumps(cache))
    out_fp.write_bytes(pickle.dumps(cache))
    print(f"完成 → {out_fp}（{len(cache)} 天）")
    if skipped:
        print(f"⚠ {len(skipped)} 天数据不足已跳过：{skipped[:5]}", file=sys.stderr)
        return 1 if len(skipped) > len(todo) // 3 else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
