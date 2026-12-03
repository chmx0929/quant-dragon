#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 模拟盘记录：把当日 pick_v7 结果写入 data/live/paper_v7.json（幂等）。"""
from __future__ import annotations
import json, subprocess, sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
LOG = ROOT / "data" / "live" / "paper_v7.json"


def main() -> int:
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "pick_v7.py"), "--types", "B"],
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0 and not r.stdout.strip():
        print("pick_v7 失败:", r.stderr[-400:], file=sys.stderr)
        return 2
    txt = r.stdout.strip()
    start = txt.find("{")
    rec = json.loads(txt[start:])
    _dd = rec.get("data_dates") or {}
    if _dd and _dd.get("aligned") is False:
        print("[paper] 跳过：数据未对齐 " + str(_dd), file=sys.stderr)
        return 3
    data = json.loads(LOG.read_text(encoding="utf-8")) if LOG.exists() else {"records": []}
    rec["recorded_at"] = datetime.now().isoformat(timespec="seconds")
    recs = [x for x in data["records"] if x.get("date") != rec["date"]]
    recs.append(rec)
    recs.sort(key=lambda x: x["date"])
    data["records"] = recs
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[paper] {rec['date']} 市场={rec['market']} 候选={rec['n_candidates']} → {LOG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
