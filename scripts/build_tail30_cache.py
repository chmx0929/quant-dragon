# -*- coding: utf-8 -*-
"""补齐 tail30 缓存：为所有候选 (信号日, 代码) 抓信号日分钟数据。

输入 artifacts/cands.json（[[date, code], ...]），输出 data/minute/tail30_cache.pkl。
支持断点续跑。
"""
import json, pickle, sys, time
from pathlib import Path
ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data" / "minute" / "tail30_cache.pkl"


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    pairs = json.loads((ROOT / "artifacts" / "cands.json").read_text(encoding="utf-8"))
    cache = pickle.loads(CACHE.read_bytes()) if CACHE.exists() else {}
    todo = [(d, c) for d, c in pairs if f"{d}_{c}" not in cache]
    seen = set()
    uniq = []
    for d, c in todo:
        if (d, c) in seen:
            continue
        seen.add((d, c))
        uniq.append((d, c))
    print(f"候选 {len(pairs)} 唯一 {len(set(map(tuple, pairs)))} 待抓 {len(uniq)} 已有 {len(cache)}", flush=True)
    ok = fail = 0
    for n, (d, c) in enumerate(uniq, 1):
        try:
            df = pro.stk_mins(ts_code=c, freq="1min",
                              start_date=f"{d[:4]}-{d[4:6]}-{d[6:]} 09:30:00",
                              end_date=f"{d[:4]}-{d[4:6]}-{d[6:]} 15:00:00")
        except Exception:  # noqa: BLE001
            fail += 1
            time.sleep(0.2)
            continue
        if df is None or len(df) < 200:
            fail += 1
            continue
        df = df.sort_values("trade_time")
        px = df["close"].astype(float).values
        cache[f"{d}_{c}"] = float((px[-1] / px[-30] - 1) * 100)
        ok += 1
        if n % 20 == 0:
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_bytes(pickle.dumps(cache))
            print(f"  {n}/{len(uniq)}", flush=True)
        time.sleep(0.05)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_bytes(pickle.dumps(cache))
    print(f"[done] 新增 {ok} 失败 {fail} 缓存 {len(cache)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
