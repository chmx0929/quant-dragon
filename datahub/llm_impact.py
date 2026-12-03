#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM 新闻影响力打分（2026-11-17 用户口径：用「利好利空程度」替代「条数」排题材）。

为什么
------
现池按 news_count 排序：一条「阿斯麦 2028 订单爆满」和一条「某公司签约」权重相同，
结果是重要的单条新闻被条数挤掉（实测 11-16 光刻机只有 3 条、一带一路 43 条）。
本模块让 LLM 对每条新闻给出：
  - polarity   -5..+5   对该题材的利好/利空强度（0=中性）
  - materiality 1..5    事件量级（5=行业级政策/龙头业绩，1=个股琐事）
  - freshness   1..3    1=已充分反映（重复/旧闻），3=全新催化
  - themes      [{name, confidence}]  仍走闭集词表
题材影响力 = Σ polarity × confidence × materiality × freshness/3，与条数无关。

缓存：按标题 hash 落盘 data/llm_impact_cache/，同条永不重复付费。
无 key / 失败 ⇒ 返回 {}，调用方回落现口径。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import urllib.error
from pathlib import Path

from datahub.llm_classify import BATCH, _post, allowed_themes, api_key

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "llm_impact_cache"
MIN_CONF = 0.5


def _hkey(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:20]


def _cache_get(text: str):
    p = CACHE_DIR / (_hkey(text) + ".json")
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("item")
    except (OSError, ValueError):
        return None


def _cache_put(text: str, item: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        (CACHE_DIR / (_hkey(text) + ".json")).write_text(
            json.dumps({"text": text[:200], "item": item}, ensure_ascii=False),
            encoding="utf-8")
    except OSError as e:
        print("[llm_impact] 缓存写入失败（%s）" % type(e).__name__, file=sys.stderr)


def _clamp(v, lo, hi, default=0.0):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def _parse(raw: str, allowed: set) -> dict:
    try:
        obj = json.loads(raw)
    except ValueError:
        m = re.search(r"\{[\s\S]*\}", raw)
        if not m:
            return {}
        try:
            obj = json.loads(m.group(0))
        except ValueError:
            return {}
    items = obj.get("items") if isinstance(obj, dict) else obj
    if not isinstance(items, list):
        return {}
    out = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            idx = int(it.get("i"))
        except (TypeError, ValueError):
            continue
        themes = []
        for t in (it.get("themes") or []):
            if isinstance(t, dict):
                name = str(t.get("name") or "")
                conf = _clamp(t.get("confidence", 0.6), 0, 1, 0.6)
            else:
                name, conf = str(t), 0.6
            if not name or (allowed and name not in allowed):
                continue
            if conf < MIN_CONF:
                continue
            themes.append({"name": name, "confidence": round(conf, 3)})
        if not themes:
            continue
        themes.sort(key=lambda x: -x["confidence"])
        out[idx] = {"polarity": _clamp(it.get("polarity"), -5, 5, 0),
                    "materiality": _clamp(it.get("materiality"), 1, 5, 3),
                    "freshness": _clamp(it.get("freshness"), 1, 3, 2),
                    "themes": themes[:3]}
    return out


def score(texts, *, timeout: int = 60, allowed=None, workers: int = 8) -> dict:
    """批量打分。返回 {输入序号: {polarity, materiality, freshness, themes}}。"""
    if not texts:
        return {}
    allowed = allowed if allowed is not None else allowed_themes()
    key = api_key()
    if not key:
        return {}
    out = {}
    todo = []
    for i, t in enumerate(texts):
        c = _cache_get(t)
        if c is not None:
            out[i] = c
        else:
            todo.append((i, t))
    vocab = "、".join(sorted(allowed)) if allowed else "（无词表）"
    sys_msg = ("你是A股舆情影响力评估器。对每条新闻标题判断它对相关概念板块的利好利空、"
               "事件量级与新鲜度。只依据已给出的事实，判断不了就给 polarity=0。")
    fmt_hint = """严格输出 JSON：{"items":[{"i":0,"polarity":0,"materiality":3,"freshness":2,"themes":[{"name":"题材名","confidence":0.0}]}]}"""
    batches = [todo[s:s + BATCH] for s in range(0, len(todo), BATCH)]

    def _one(chunk):
        lines = "\n".join("%d. %s" % (n, t.replace("\n", " ")[:140])
                           for n, (_i, t) in enumerate(chunk))
        user = ("可选题材词表（只能从这里选）：\n%s\n\n待评估标题（编号从0开始）：\n%s\n\n"
                "对每条输出 polarity(-5..5 利好利空)、materiality(1..5 事件量级)、"
                "freshness(1=旧闻已反映,2=一般,3=全新催化)、themes([{name,confidence}])。"
                "%s" % (vocab, lines, fmt_hint))
        try:
            raw = _post([{"role": "system", "content": sys_msg},
                         {"role": "user", "content": user}], key=key, timeout=timeout)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError) as e:
            print("[llm_impact] 批次失败（%s），跳过" % type(e).__name__, file=sys.stderr)
            return []
        parsed = _parse(raw, allowed)
        got_list = []
        for n, (orig_i, t) in enumerate(chunk):
            got = parsed.get(n)
            if got is None:
                continue
            got_list.append((orig_i, t, got))
        return got_list

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as ex:
        for got_list in ex.map(_one, batches):
            for orig_i, t, got in got_list:
                out[orig_i] = got
                _cache_put(t, got)
    return out


def theme_impact(scored: dict, texts) -> dict:
    """把逐条打分聚合成 {题材: {impact, n, bull, bear, top}}。"""
    agg = {}
    for i, item in scored.items():
        if i < 0 or i >= len(texts):
            continue
        pol = float(item.get("polarity") or 0)
        mat = float(item.get("materiality") or 3)
        fre = float(item.get("freshness") or 2)
        for t in item.get("themes") or []:
            name = t["name"]
            w = float(t.get("confidence") or 0.6) * mat * fre / 3.0
            d = agg.setdefault(name, {"impact": 0.0, "n": 0, "bull": 0, "bear": 0, "top": []})
            d["impact"] += pol * w
            d["n"] += 1
            if pol > 0:
                d["bull"] += 1
            elif pol < 0:
                d["bear"] += 1
            d["top"].append((abs(pol) * w, texts[i][:60]))
    for d in agg.values():
        d["top"] = [x[1] for x in sorted(d["top"], reverse=True)[:3]]
        d["impact"] = round(d["impact"], 2)
    return agg