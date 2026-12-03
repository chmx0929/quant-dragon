#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pre-open refresh for QuantBox: run at ~21:00 on a trading day.

- skip non-trading days
- refresh rank/concepts/indices/schemes/regime/portfolio/health
- refresh first-limit probabilities
- verify market_date == today and target == next trading day
- archive the snapshot for forward audit
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DATA = ROOT / "data" / "plugin"
STATUS = DATA / "quantbox_preopen.json"
HIST = DATA / "history"
PY = sys.executable
#: 交易日历查询上界。原来写死 "20261231"：2027 年起 past/future 全空 ⇒ 定时任务静默 skip。
CAL_END = (datetime.now() + timedelta(days=400)).strftime("%Y%m%d")
CAL_START = (datetime.now() - timedelta(days=400)).strftime("%Y%m%d")


def _pro():
    import tushare as ts
    from config.settings import tushare_token
    return ts.pro_api(tushare_token())


def _next_trade(pro, after: str) -> str:
    cal = pro.trade_cal(exchange="SSE", is_open="1", start_date=after, end_date=CAL_END)
    ds = sorted(str(d) for d in cal["cal_date"].tolist() if str(d) > after)
    return ds[0] if ds else ""


def _run(name: str) -> tuple[bool, str]:
    r = subprocess.run([PY, str(ROOT / "scripts" / name)], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200)
    return r.returncode == 0, (r.stdout or "")[-2000:] + (r.stderr or "")[-2000:]


def _run_module(module: str) -> tuple[bool, str]:
    r = subprocess.run([PY, "-m", module], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200)
    return r.returncode == 0, (r.stdout or "")[-2000:] + (r.stderr or "")[-2000:]


def _read(name: str) -> dict:
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def main() -> int:
    now = datetime.now()
    today = now.strftime("%Y%m%d")
    pro = _pro()
    # The job runs at 21:00 on the night BEFORE a trading day.
    # On Sunday night: expected market data = Friday, target = Monday.
    cal = pro.trade_cal(exchange="SSE", start_date=CAL_START, end_date=CAL_END)
    opens = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"].tolist())
    past = [d for d in opens if d <= today]
    future = [d for d in opens if d > today]
    if not past or not future:
        STATUS.write_text(json.dumps({"generated_at": now.isoformat(timespec="seconds"),
                                      "as_of": today, "ok": True, "skipped": "no_trade_window"},
                                     ensure_ascii=False, indent=2), encoding="utf-8")
        print("no trade window, skip")
        return 0
    expected_market = past[-1]
    expected_target = future[0]
    steps = []
    # Only rerun the local picker on a trading day, or the night before one.
    # Saturday before Monday is not "night before" (Sunday is); avoid rewriting
    # a historical Friday pick on an extra Saturday run.
    tomorrow = (now + timedelta(days=1)).strftime("%Y%m%d")
    should_pick = today in opens or tomorrow in opens
    if should_pick:
        ok_pick, out_pick = _run_module("engine.pick")
        steps.append({"step": "local_system", "ok": ok_pick, "tail": out_pick})
    else:
        steps.append({"step": "local_system", "ok": True, "skipped": "not trading day / night before"})
    # retry the full snapshot if today's Tushare daily is not yet available
    for attempt in range(3):
        ok, out = _run("export_quantbox_all.py")
        steps.append({"step": "export_all", "attempt": attempt + 1, "ok": ok, "tail": out})
        schemes = _read("quantbox_schemes.json")
        if schemes.get("market_date") == expected_market:
            break
        print(f"market_date={schemes.get('market_date')} != {expected_market}; wait 5m", flush=True)
        time.sleep(300)
    schemes = _read("quantbox_schemes.json")
    ok_first, out_first = _run("export_quantbox_first_limit.py")
    steps.append({"step": "first_limit", "ok": ok_first, "tail": out_first})
    ok_health, out_health = _run("export_quantbox_health.py")
    steps.append({"step": "health_after_first", "ok": ok_health, "tail": out_health})
    target = expected_target
    expected = schemes.get("target_trade_date") or ""
    fresh = schemes.get("market_date") == expected_market and expected == target
    status = {"generated_at": datetime.now().isoformat(timespec="seconds"), "as_of": today,
              "expected_market_date": expected_market,
              "market_date": schemes.get("market_date"), "target_trade_date": expected,
              "expected_target": target, "fresh": fresh, "ok": fresh, "steps": steps}
    STATUS.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    if fresh:
        HIST.mkdir(parents=True, exist_ok=True)
        dest = HIST / expected_market
        dest.mkdir(parents=True, exist_ok=True)
        for name in ("quantbox_schemes.json", "quantbox_first_limit.json",
                     "quantbox_regime.json", "quantbox_portfolio.json", "quantbox_health.json"):
            src = DATA / name
            if src.exists():
                shutil.copy2(src, dest / name)
        (dest / "manifest.json").write_text(json.dumps(
            {"as_of": expected_market, "target_trade_date": target, "files": sorted(p.name for p in dest.glob("*.json"))},
            ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(status, ensure_ascii=False, indent=1))
    return 0 if fresh else 2


if __name__ == "__main__":
    raise SystemExit(main())
