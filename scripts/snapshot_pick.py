#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""盘中快照选股（端到端验证）：用实时行情合成"今天已收盘"的一根日线，跑正版 pick_v7。

只写临时缓存 artifacts/snapshot_marketx.pkl，**不动** data/backtest/cache 里的正式数据。

用法：
  python scripts/snapshot_pick.py            # 用当前实时价当收盘价
"""
from __future__ import annotations
import json, pickle, subprocess, sys, time
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
TMP = ROOT / "artifacts" / "snapshot_marketx.pkl"


def main() -> int:
    from datahub.realtime import fetch_quotes
    src = sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(src.read_bytes())
    last = sorted(str(k) for k in mkt)[-1]
    today = datetime.now().strftime("%Y%m%d")
    if today in mkt:
        print(f"缓存里已有 {today}，直接用")
    else:
        codes = list(mkt[last])
        print(f"拉实时行情：{len(codes)} 只 …", flush=True)
        quotes, _fails = fetch_quotes(codes)
        day = {}
        for c in codes:
            q = quotes.get(c) or {}
            px = float(q.get("price") or 0)
            pc = float(q.get("pre_close") or 0)
            if px <= 0 or pc <= 0:
                continue
            day[c] = {"open": float(q.get("open") or px), "high": float(q.get("high") or px),
                      "low": float(q.get("low") or px), "close": px, "pre_close": pc,
                      "vol": float(q.get("vol") or 0),
                      "amount": float(q.get("amount_wan") or 0) * 10.0,
                      "pct_chg": (px / pc - 1) * 100}
        if not day:
            print("实时行情为空，放弃", file=sys.stderr)
            return 3
        mkt[today] = day
        print(f"合成 {today}：{len(day)} 只（示例 {list(day)[0]} {day[list(day)[0]]}）")
    TMP.parent.mkdir(parents=True, exist_ok=True)
    TMP.write_bytes(pickle.dumps(mkt))
    cmd = [sys.executable, str(ROOT / "scripts" / "pick_v7.py"), "--cache", str(TMP), "--end", today]
    ofc = ROOT / "reports" / "pick_v7.json"
    bak = ofc.read_bytes() if ofc.exists() else None
    snap_out = ROOT / "reports" / "pick_snapshot.json"
    n = 0
    names = []
    rc = 1
    try:
        r = subprocess.run(cmd, cwd=ROOT, text=True, encoding="utf-8", errors="replace",
                           capture_output=True)
        rc = r.returncode
        if ofc.exists():
            try:
                d = json.loads(ofc.read_text(encoding="utf-8"))
                snap_out.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
                n = d.get("n_candidates") or 0
                names = [f"{c.get('name')}({c.get('code')}) {c.get('type')}" for c in (d.get("candidates") or [])]
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] 快照结果读取失败：{exc}", file=sys.stderr)
    finally:
        # ★ 2026-12-04 修：无论成功/异常都必须还原正式信号，否则盘中快照会覆盖 09:00/20:00 产物
        try:
            if bak is not None:
                ofc.write_bytes(bak)
            elif ofc.exists():
                ofc.unlink()
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] 正式信号还原失败：{exc}", file=sys.stderr)
    print(f"[快照选股] 基准日 {today} 候选 {n} 只" + ("：" + "、".join(names) if names else ""))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
