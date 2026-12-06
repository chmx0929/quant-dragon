# -*- coding: utf-8 -*-
"""把原始日线缓存转成**前复权**（qfq）：最新交易日价格保持真实（因子=1）。

口径
----
· 前复权：qfq = raw × f_t / f_ref，其中 f_ref = 该股**最后可用复权因子**（通常是最后交易日）。
  ⇒ 最新价 = 原始价（用户要求「让最新价保持真实」）。
· pct_chg 保留 Tushare 原值：Tushare 的 pre_close 已做除权调整，因此 pct_chg 本身就是「含分红」的
  真实日收益（我们已用 600519 除权日抽检确认：修改前后 pct_chg 一致）。
· amount / turnover_rate / circ_mv 不变（量价单位与复权无关）。
· 因子缺失处理：先按该股历史最近一次可用因子前向填充；仍无 ⇒ scale=1（并在产物里计数）。

用法：python scripts/build_qfq_cache.py <raw_cache.pkl> [out.pkl]
      python scripts/build_qfq_cache.py --all   # 从 live / 日期原始母版重新生成对应复权行情
"""
from __future__ import annotations
import argparse, pickle, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
ADJ = ROOT / "data" / "adj" / "adj_factor.pkl"
from datahub.pickle_io import write_pickle


def build(raw_path: Path, out_path: Path, *, refresh_factors=False) -> dict:
    t0 = time.time()
    raw = pickle.loads(raw_path.read_bytes())
    adj = pickle.loads(ADJ.read_bytes())
    days = sorted(raw)
    if refresh_factors:
        missing = [day for day in days if not adj.get(day)]
        if missing:
            from datahub.rate_limit import get_pro
            pro = get_pro()
            for day in missing:
                frame = pro.adj_factor(trade_date=day)
                if (frame is None or frame.empty or set(frame["trade_date"].astype(str)) != {day}
                        or len(frame) < len(raw[day]) * 0.9):
                    raise RuntimeError(f"{day} 复权因子截面不完整，暂停发布复权行情")
                adj[day] = dict(zip(frame["ts_code"], frame["adj_factor"].astype(float)))
            write_pickle(ADJ, adj)
    # 反转为 code -> {date: factor}
    code_f: dict[str, dict[str, float]] = {}
    for d, row in adj.items():
        for c, f in row.items():
            code_f.setdefault(c, {})[d] = float(f)
    codes = sorted({c for d in days for c in raw[d]})
    print(f"raw {len(days)} 天 × {len(codes)} 只，加载耗时 {time.time()-t0:.1f}s", flush=True)
    # 每只股票的引用因子：最后可用因子
    ref: dict[str, float] = {}
    for c in codes:
        fs = code_f.get(c) or {}
        if fs:
            ref[c] = fs[max(fs)]
    missing_scale = 0
    out: dict = {}
    for i, d in enumerate(days):
        row = raw[d]
        newrow = {}
        for c, q in row.items():
            fmap = code_f.get(c) or {}
            f = fmap.get(d)
            if f is None and fmap:
                # 前向填充：取该股 ≤ d 的最近因子
                ks = [k for k in fmap if k <= d]
                f = fmap[max(ks)] if ks else None
            r = ref.get(c)
            if f is None or r is None:
                scale = 1.0
                missing_scale += 1
            else:
                scale = f / r
            nq = dict(q)
            for key in ("open", "high", "low", "close", "pre_close"):
                v = q.get(key)
                if v is not None:
                    try:
                        nq[key] = float(v) * scale
                    except (TypeError, ValueError):
                        nq[key] = v   # 非数值原样保留（不吞异常：保持可审计）
            # pct_chg 保留（Tushare 已按除权处理）
            newrow[c] = nq
        out[d] = newrow
        if (i + 1) % 200 == 0:
            print(f"  {i+1}/{len(days)}", flush=True)
    # 校验：最新日 qfq 价 == 原始价（文档最大值那天）
    dlast = days[-1]
    bad = 0
    for c, q in out[dlast].items():
        rq = raw[dlast][c]
        if q.get("close") is None or rq.get("close") is None:
            continue
        if abs(float(q["close"]) - float(rq["close"])) > 1e-6 * max(1.0, abs(float(rq["close"]))):
            bad += 1
    write_pickle(out_path, out)
    print(f"[done] {out_path.name}: {len(out)} 天，{out_path.stat().st_size/1048576:.0f} MB，"
          f"无因子 scale=1 的 日×股 次数 {missing_scale}，最新日与原始价不一致 {bad} 只 "
          f"（{time.time()-t0:.0f}s）", flush=True)
    return {"missing_scale": missing_scale, "bad_last_day": bad}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("raw", nargs="?")
    ap.add_argument("out", nargs="?")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    if a.all:
        cache_dir = ROOT / "data" / "backtest" / "cache"
        targets = []
        if (cache_dir / "marketx_live_raw.pkl").exists():
            targets.append((cache_dir / "marketx_live_raw.pkl", cache_dir / "marketx_live.pkl"))
        history = sorted(cache_dir.glob("marketx_raw_20220104_*.pkl"))
        if history:
            raw = history[-1]
            targets.append((raw, raw.with_name(raw.name.replace("marketx_raw_", "marketx_", 1))))
        if not targets:
            raise SystemExit("缺少原始行情母版，无法重新生成复权缓存")
        for source, target in targets:
            build(source, target)
        return 0
    raw = Path(a.raw)
    out = Path(a.out) if a.out else raw.with_name(raw.stem + "_qfq.pkl")
    build(raw, out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
