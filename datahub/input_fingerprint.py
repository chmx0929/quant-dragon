#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""输入指纹：把「这一轮到底读了哪份数据」固化成可核对的字段（2026-11-20）。

为什么
------
同一 as_of 两次运行给出不同推荐（08:22 良信股份 / 08:23 TCL智家），排查发现：
新闻文件仍在重写（行数 3125 vs 3118）、11-19 日线是否已并入 MA20 窗口不一致，
导致 3 只贴 MA20 的候选「站上/跌破」标签翻转。产物里原先**没有任何字段**能看出这一点。

本模块只读本地文件与调用方传入的已算好的字段，不额外打接口。
指纹相同的两次运行**必须**给出相同结果（可写成幂等断言）。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONCEPTS = ROOT / "data" / "plugin" / "quantbox_concepts.json"
CACHE = ROOT / "data" / "backtest" / "cache"


def _concepts() -> dict:
    try:
        d = json.loads(CONCEPTS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"trade_date": "", "rows": 0}
    return {"trade_date": str(d.get("trade_date") or ""),
            "rows": len(d.get("rows") or [])}


def _marketx() -> dict:
    try:
        files = sorted(CACHE.glob("marketx_20220104_*.pkl"))
    except OSError:
        return {"file": "", "size": 0}
    if not files:
        return {"file": "", "size": 0}
    p = files[-1]
    try:
        size = p.stat().st_size
    except OSError:
        size = 0
    return {"file": p.name, "size": size}


def collect(*, as_of: str, news_date: str = "", news_rows: int = 0,
            ladder_date: str = "", data_latest: str = "",
            themes: list | None = None) -> dict:
    """收集本轮输入指纹；返回 {字段..., hash}。纯本地，不联网。"""
    con = _concepts()
    mk = _marketx()
    th = sorted(str(t) for t in (themes or []))
    body = {
        "as_of": str(as_of),
        "news_date": str(news_date or ""),
        "news_rows": int(news_rows or 0),
        "ladder_date": str(ladder_date or ""),
        "data_latest": str(data_latest or ""),
        "concepts_trade_date": con["trade_date"],
        "concepts_rows": con["rows"],
        "marketx_file": mk["file"],
        "marketx_size": mk["size"],
        "themes": th,
    }
    h = hashlib.sha1(json.dumps(body, ensure_ascii=False, sort_keys=True)
                     .encode("utf-8")).hexdigest()[:12]
    return {**body, "hash": h}


def diff(a: dict | None, b: dict | None) -> list:
    """比较两个指纹，返回发生变化的字段名（跳过 hash 本身）。"""
    if not a or not b:
        return []
    keys = [k for k in b if k != "hash"]
    return [k for k in keys if a.get(k) != b.get(k)]