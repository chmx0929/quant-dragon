# -*- coding: utf-8 -*-
"""PIT 题材闸门：只允许「T 日真实在动」的题材进入候选。

背景（2026-11-07 实测）
----------------------
- 概念指数上市日的前视很小：当前 40 题材里只有 3 个在 2024 年后上市
  （IP经济 20241126、AI眼镜 20240814、合成生物 20240430），2025 年后 0 个。
- 真正的前视是「用当前热度榜回看历史」：当前 Top40 中有 17 个题材在 2024 年的
  开盘啦题材标签里从未出现；PIT 每月 Top40 与当前 Top40 字面重合仅 0~3。
- 因此闸门不能只按 list_date 过滤，而要看 **T 日该题材是否有涨停股**。

数据与匹配
----------
- 活跃度：`data/backtest/cache/pit_theme_tags.pkl`（kpl_list 按月回补，688 日/780 题材）
- 上市日：`ths_index.list_date`，缓存 `data/backtest/cache/ths_index_meta.pkl`
- 命名体系不同：40 个 THS 题材中 25 个精确匹配、7 个模糊匹配、8 个无法匹配。
  **无法匹配的题材一律放行**（保守），避免把「匹配不上」误判成「不活跃」。

用法
----
    gate = make_gate("active")        # 只保留 T 日有涨停的题材
    gate = make_gate("listdate")      # 只剔除 T 日尚未上市的概念
    gate = make_gate("both")
    gate(day, theme) -> bool
"""
from __future__ import annotations

import pickle
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "backtest" / "cache"
TAG_CACHE = CACHE / "pit_theme_tags.pkl"
THS_META = CACHE / "ths_index_meta.pkl"

_STOP = re.compile(r"[（(].*?[)）]|概念|指数|板块|行业|主题")


def _norm(s: str) -> str:
    return _STOP.sub("", str(s)).strip()


@lru_cache(maxsize=4)
def _load(mode: str = "active") -> dict:
    tags = pickle.loads(TAG_CACHE.read_bytes())["panel"] if TAG_CACHE.exists() else {}
    # theme -> 匹配到的 kpl 标签集合（精确优先，其次包含关系）
    all_names = set()
    for m in tags.values():
        all_names |= set(m)
    norm_to_tags: dict[str, set[str]] = {}
    for t in all_names:
        norm_to_tags.setdefault(_norm(t), set()).add(t)
    mapping: dict[str, set[str]] = {}
    for n, ts in norm_to_tags.items():
        if n:
            mapping[n] = set(ts)
    return {"panel": tags, "mapping": mapping}


def match_theme(theme: str) -> set[str]:
    """返回该 THS 题材对应的 kpl 标签集合；空集表示无法匹配（调用方应放行）。"""
    d = _load()
    n = _norm(theme)
    if not n:
        return set()
    if n in d["mapping"]:
        return set(d["mapping"][n])
    out = set()
    for nt, ts in d["mapping"].items():
        if nt and (nt in n or n in nt) and min(len(nt), len(n)) >= 2:
            out |= ts
    return out


def _ths_meta() -> dict:
    if THS_META.exists():
        return pickle.loads(THS_META.read_bytes())
    return {}


def make_gate(mode: str = "active", window: int = 1):
    """mode: off / active / listdate / both。window 为活跃度回看交易日数。"""
    if mode == "off":
        return None
    d = _load()
    panel = d["panel"]
    days = sorted(panel)
    idx = {day: i for i, day in enumerate(days)}
    matched = {t: match_theme(t) for t in set()}

    def active(day: str, theme: str) -> bool:
        tags = matched.get(theme)
        if tags is None:
            tags = matched[theme] = match_theme(theme)
        if not tags:
            return True                      # 无法匹配 ⇒ 放行，避免误杀
        i = idx.get(day)
        if i is None:
            # 当天不在 kpl 覆盖内（早于 2024-01 或缺失）：用最近一个覆盖日
            prev = [j for j in range(len(days) - 1, -1, -1) if days[j] <= day]
            if not prev:
                return True
            i = prev[0]
        for j in range(max(0, i - window + 1), i + 1):
            if tags & set(panel.get(days[j], {})):
                return True
        return False

    meta = _ths_meta() if mode in ("listdate", "both") else {}

    def listdate(day: str, theme: str) -> bool:
        ld = str(meta.get(theme) or "")
        return not ld or ld <= day

    if mode == "active":
        return active
    if mode == "listdate":
        return listdate

    def both(day: str, theme: str) -> bool:
        return listdate(day, theme) and active(day, theme)

    return both
