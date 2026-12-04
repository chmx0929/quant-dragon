# -*- coding: utf-8 -*-
"""全量拉取 THS 指数（四类：N概念/I行业/S特色/TH主题）的日线与成分。

输出：
  data/ths/ths_index.pkl         全部指数元信息（ts_code/name/count/type/list_date）
  data/ths/idx_daily.pkl         {ts_code: {date: {close, pct_chg, vol}}}
  data/ths/member_all.pkl        {ts_code: [con_code,...]}（当前快照）
断点续跑。
"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT_IDX = ROOT / "data" / "ths" / "ths_index.pkl"
OUT_DAY = ROOT / "data" / "ths" / "idx_daily.pkl"
OUT_MEM = ROOT / "data" / "ths" / "member_all.pkl"
KEEP = ("N", "I", "S", "TH")


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    if OUT_IDX.exists():
        idx = pickle.loads(OUT_IDX.read_bytes())
    else:
        df = pro.ths_index()
        def _i(v):
            try:
                return 0 if v is None or v != v else int(v)   # NaN 检测
            except (TypeError, ValueError):
                return 0
        idx = [{"ts_code": str(r["ts_code"]), "name": str(r["name"]), "count": _i(r.get("count")),
                "type": str(r.get("type") or ""), "list_date": str(r.get("list_date") or "")}
               for _, r in df.iterrows()]
        OUT_IDX.parent.mkdir(parents=True, exist_ok=True)
        OUT_IDX.write_bytes(pickle.dumps(idx))
    idx = [x for x in idx if x["type"] in KEEP]
    print(f"[索引] 保留四类 {len(idx)} 个（N/I/S/TH）", flush=True)

    daily = pickle.loads(OUT_DAY.read_bytes()) if OUT_DAY.exists() else {}
    mem = pickle.loads(OUT_MEM.read_bytes()) if OUT_MEM.exists() else {}
    todo = [x["ts_code"] for x in idx if x["ts_code"] not in daily]
    print(f"[日线] 待拉 {len(todo)}", flush=True)
    for n, code in enumerate(todo, 1):
        try:
            df = pro.ths_daily(ts_code=code, start_date="20220101", end_date="20261231")
            if df is not None and len(df):
                daily[code] = {str(r["trade_date"]): {"close": float(r["close"]),
                                                      "pct_chg": float(r.get("pct_change") or 0),
                                                      "vol": float(r.get("vol") or 0)}
                               for _, r in df.iterrows()}
            else:
                daily[code] = {}
        except Exception:  # noqa: BLE001
            continue
        if n % 100 == 0:
            OUT_DAY.write_bytes(pickle.dumps(daily))
            print(f"  日线 {n}/{len(todo)}", flush=True)
        time.sleep(0.12)
    OUT_DAY.write_bytes(pickle.dumps(daily))

    todo_m = [x["ts_code"] for x in idx if x["ts_code"] not in mem]
    print(f"[成分] 待拉 {len(todo_m)}", flush=True)
    for n, code in enumerate(todo_m, 1):
        try:
            df = pro.ths_member(ts_code=code)
            mem[code] = [] if df is None else [str(r["con_code"]) for _, r in df.iterrows()
                                               if str(r.get("con_code", "")).endswith((".SZ", ".SH", ".BJ"))]
        except Exception:  # noqa: BLE001
            continue
        if n % 100 == 0:
            OUT_MEM.write_bytes(pickle.dumps(mem))
            print(f"  成分 {n}/{len(todo_m)}", flush=True)
        time.sleep(0.12)
    OUT_MEM.write_bytes(pickle.dumps(mem))
    print(f"[done] 日线 {len(daily)} 个指数 / 成分 {len(mem)} 个", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
