#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""为全项目看板读取本机实盘追踪数据。只读，不联网、不下单。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "data/live"


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def data():
    days = []
    for path in sorted(LIVE.glob("daily_*.json")):
        doc = read_json(path)
        if not doc:
            continue
        ctx = doc.get("context") or {}
        plan = ctx.get("entry_plan") or {}
        params = doc.get("params") or {}
        days.append({
            "date": doc.get("as_of") or path.stem.replace("daily_", ""),
            "run_date": doc.get("run_date"),
            "n_candidates": doc.get("n_candidates"),
            "n_recommend": doc.get("n_recommend"),
            "market": doc.get("market"),
            "profile": params.get("rule_profile") or ("p01_net" if params.get("pct_b") == 6.0 else ""),
            "sha256": params.get("sha256") or "",
            "buy_code": plan.get("buy_code"),
            "plan_mode": plan.get("mode"),
            "pick_file": doc.get("pick_file"),
        })
    fills = []
    for line in (LIVE / "v7_fills.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                fills.append(json.loads(line))
            except ValueError:
                pass
    positions = (read_json(LIVE / "v7_positions.json") or {}).get("positions") or []
    return {
        "days": days[::-1],
        "fills": fills[::-1],
        "positions": positions,
        "role": {
            "profile": "p01_peer_12_4_19",
            "sha": "5fd30d26240fba23",
            "waves": 5954,
            "roles": 102875,
            "history": 5285,
            "effective": "20261214",
        },
    }
