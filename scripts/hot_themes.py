# -*- coding: utf-8 -*-
"""概念指数强度扫描 —— 补上「题材池漏掉普涨型赛道」的盲区。

问题（2026-11-05）
  题材池靠「当日涨停股的题材标签」聚合、且要求同标签 ≥3 只涨停。
  同花顺子标签很细，一个大奖道的涨停被拆散后每个都不达标 ⇒ 整个赛道被漏。
  实测：芯片概念 943 只、均涨 +2.52%、涨停 25 只，系统 12 个题材池里却没有半导体。

本模块
  不依赖涨停聚合，直接按**概念指数成分股的实时涨跌**算强度：
    · 均涨幅（等权）      · 涨停家数（≥9.5%）   · 涨超 5% 家数   · 成分数
  然后与当日题材池对比，标出「强势但未进池」的赛道。

用法
  python scripts/hot_themes.py                 # 打印 Top 15
  python scripts/hot_themes.py --top 20 --json  # 输出 JSON（供报告注入）
"""
from __future__ import annotations

import argparse
import json
import pickle
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MAP = ROOT / "data" / "concepts" / "member_map.pkl"
MIN_MEMBERS = 10      # 成分太少的指数不参与（易被单只票扭曲）
BATCH = 150


def _quotes(codes: list[str]) -> dict[str, float]:
    """批量取实时价 → {code: 今日涨跌%}。分批以避免单次请求过大。"""
    from datahub.realtime import fetch_quotes
    out: dict[str, float] = {}
    for i in range(0, len(codes), BATCH):
        q, _ = fetch_quotes(codes[i:i + BATCH])
        for c, v in (q or {}).items():
            try:
                px, pc = float(v.get("price") or 0), float(v.get("pre_close") or 0)
            except (TypeError, ValueError):
                continue
            if px > 0 and pc > 0:
                out[c] = (px / pc - 1) * 100
    return out


def _main_board(code: str) -> bool:
    """沪深主板（600/601/603/605/000/001/002/003）。
    ★ 2026-11-05 修 bug：原实现把**港股(1919)/北交所(358)/创业板(1412)/科创板(619)** 一并计入
      概念均涨 ⇒ ①与选股域（沪深主板非 ST）不一致；②涨停阈值 9.5% 对 20cm 板块不成立，
      会漏判涨停。改为只统计主板，口径与 quant/screen 对齐。
    """
    n = str(code).split(".")[0]
    return n.startswith(("600", "601", "603", "605", "000", "001", "002", "003"))


def main_codes() -> list[str]:
    """全部概念的沪深主板成分（去重）。供上层一次取行情、多处复用。"""
    pack = pickle.loads(MAP.read_bytes())
    return sorted({s for lst in pack["members"].values() for s in lst if _main_board(s)})


def scan(top: int = 15, quotes: dict | None = None) -> list[dict]:
    if not MAP.exists():
        raise SystemExit(f"缺 {MAP}，先跑 scripts/build_concept_map.py")
    pack = pickle.loads(MAP.read_bytes())
    concepts, members = pack["concepts"], pack["members"]
    all_codes = sorted({s for lst in members.values() for s in lst if _main_board(s)})
    if quotes is None:
        pct = _quotes(all_codes)
    else:
        # ★ 2026-11-05：外部传的是**原始行情 dict**（{code:{price,pre_close,name}}），
        #   由本函数统一换算成涨跌%，避免调用方各转一套（曾把 float 当 dict 用 ⇒ AttributeError）。
        pct = {}
        for _c, _v in quotes.items():
            try:
                _px, _pc = float(_v.get("price") or 0), float(_v.get("pre_close") or 0)
            except (AttributeError, TypeError, ValueError):
                continue
            if _px > 0 and _pc > 0:
                pct[_c] = (_px / _pc - 1) * 100
    res = []
    for code, lst in members.items():
        vals = [pct[s] for s in lst if s in pct and _main_board(s)]
        if len(vals) < MIN_MEMBERS:
            continue
        res.append({
            "code": code, "name": concepts.get(code) or code,
            "n": len(vals), "avg": statistics.fmean(vals),
            "limit": sum(1 for x in vals if x >= 9.5),
            "up5": sum(1 for x in vals if x >= 5),
            "up": sum(1 for x in vals if x > 0),
        })
    res.sort(key=lambda x: (-x["avg"], -x["limit"]))
    return res[:top]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    rows = scan(a.top)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    print(f"{'概念':18s}{'均涨':>8s}{'成分':>6s}{'涨停':>5s}{'涨>5%':>6s}{'上涨占比':>9s}")
    print("-" * 56)
    for r in rows:
        print(f"{r['name']:18s}{r['avg']:>+7.2f}%{r['n']:>6d}{r['limit']:>5d}{r['up5']:>6d}"
              f"{r['up']/r['n']*100:>8.0f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
