#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Write a machine-readable freshness manifest for the QuantBox plugin."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "data" / "plugin"
OUT = PLUGIN / "quantbox_health.json"


def _date(v):
    return re.sub(r"[^0-9]", "", str(v or ""))[:8]


def _stale(d, latest):
    """落后于最新行情日（或缺失）才算 stale；比行情更新的新鲜数据不算落后。"""
    return (not d) or (not latest) or d < latest


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def main() -> int:
    rank = _read(PLUGIN / "quantbox_rank.json")
    concepts = _read(PLUGIN / "quantbox_concepts.json")
    indices = _read(PLUGIN / "quantbox_indices.json")
    schemes = _read(PLUGIN / "quantbox_schemes.json")
    # 方案清单本身不带日期时，用文件级 market_date 兜底（见下方 scheme_dates）。
    backtest = _read(PLUGIN / "quantbox_scheme_backtest.json")
    portfolio = _read(PLUGIN / "quantbox_portfolio.json")
    first_limit = _read(PLUGIN / "quantbox_first_limit.json")
    regime = _read(PLUGIN / "quantbox_regime.json")
    taxonomy = _read(PLUGIN / "quantbox_taxonomy.json")
    health = _read(ROOT / "artifacts" / "current_strategy_health.json")
    news_files = sorted((ROOT / "data" / "news").glob("news_*.jsonl"))
    news_date = _date(news_files[-1].stem.replace("news_", "")) if news_files else ""
    # schemes 有两种写法：export_quantbox_schemes.py 输出 dict，export_panel_v7.py 输出 list。
    # 2026-12-03 前这里直接 .items()，panel 版一跑就把健康导出打崩（AttributeError）。
    _scheme_rows = schemes.get("schemes") or {}
    if isinstance(_scheme_rows, dict):
        scheme_dates = {str(k): _date(v.get("date")) for k, v in _scheme_rows.items() if isinstance(v, dict)}
    elif isinstance(_scheme_rows, list):
        scheme_dates = {str(i): _date(v.get("date")) for i, v in enumerate(_scheme_rows) if isinstance(v, dict)}
    else:
        scheme_dates = {}
    # panel_v7 输出的四条方案没有 per-scheme date ⇒ 之前 _date(None)="" 全被误判
    # stale。没有逐条日期就用文件级 market_date。
    if not scheme_dates or all(v == "" for v in scheme_dates.values()):
        _md = _date(schemes.get("market_date"))
        scheme_dates = {"__file__": _md} if _md else {}
    # ★ 2026-12-03：行情缓存（marketx）是**外部基准**。此前 latest 只取各产物的最大值，
    #   所有产物一起停在 12-01 时 latest 就是 12-01，stale 永远是空 —— 全局落后一天
    #   也报「全部最新」。把行情缓存日并进基准，产物落后一天立刻可见。
    _mkt_files = sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))
    market_date = _date(_mkt_files[-1].stem.split("_")[2]) if _mkt_files else ""
    index_date = max((_date(x.get("time")) for x in (indices.get("indices") or [])), default="")
    # ★ 2026-11-15：latest 只由**行情类**产物决定。此前把 news_date 也算进来，
    #   周六/周日跑过生产链路后 data/news 会出现非交易日文件 ⇒ latest 被抬到周末，
    #   六个行情产物全被误标 stale（实测 20261115 周日：latest=20261115、6 项误报）。
    latest = max([_date(rank.get("date")), _date(concepts.get("trade_date")),
                  _date(schemes.get("market_date")), index_date, market_date] or [""])
    items = [
        {"key": "market", "label": "行情缓存", "date": market_date, "rows": len(_mkt_files),
         "source": "marketx cache", "stale": _stale(market_date, latest)},
        {"key": "taxonomy", "label": "个股画像", "date": _date(taxonomy.get("date")),
         "rows": len(taxonomy.get("stocks") or {}), "source": "quantbox_taxonomy.json",
         "stale": _stale(_date(taxonomy.get("date")), latest)},
        {"key": "rank", "label": "榜单", "date": _date(rank.get("date")), "rows": len(rank.get("rows") or []),
         "source": rank.get("source") or "", "stale": _stale(_date(rank.get("date")), latest)},
        {"key": "concepts", "label": "概念", "date": _date(concepts.get("trade_date")), "rows": len(concepts.get("rows") or []),
         "source": concepts.get("source") or "", "stale": _stale(_date(concepts.get("trade_date")), latest)},
        {"key": "indices", "label": "指数", "date": max((_date(x.get("time")) for x in (indices.get("indices") or [])), default=""),
         "rows": len(indices.get("indices") or []), "source": indices.get("source") or "", "stale": False},
        {"key": "news", "label": "快讯", "date": news_date, "rows": len(news_files),
         "source": "data/news/*.jsonl",
         # 快讯可以比行情新（周末也有快讯）⇒ 只有**落后于行情日**才算 stale。
         "stale": _stale(news_date, latest)},
        {"key": "schemes", "label": "五方案", "date": _date(schemes.get("market_date")), "rows": len(_scheme_rows) if hasattr(_scheme_rows, "__len__") else 0,
         "source": "quantbox_schemes.json",
         # 舆情方案按「最新新闻日」落 date，可比行情日新 ⇒ 同样用「落后」判据。
         "stale": any(_stale(d, latest) for d in scheme_dates.values())},
        {"key": "portfolio", "label": "组合", "date": _date(portfolio.get("date")), "rows": len(portfolio.get("picks") or []),
         "source": "quantbox_portfolio.json", "stale": _stale(_date(portfolio.get("date")), latest)},
        {"key": "regime", "label": "稳健低吸", "date": _date(regime.get("date")), "rows": 1 if regime.get("trade") else 0,
         "source": "quantbox_regime.json", "stale": _stale(_date(regime.get("date")), latest)},
        {"key": "first_limit", "label": "首板概率", "date": _date(first_limit.get("date")), "rows": len(first_limit.get("predictions") or []),
         "source": "quantbox_first_limit.json", "stale": _stale(_date(first_limit.get("date")), latest)},
        {"key": "backtest", "label": "方案回测", "date": _date((backtest.get("period") or [""])[-1]),
         "rows": len(backtest.get("schemes") or {}), "source": "quantbox_scheme_backtest.json",
         "stale": False, "note": "回测需要未来3日，天然止于最新可验证日"},
        {"key": "strategy_health", "label": "策略健康(模拟)", "date": _date((health.get("period") or [""])[-1]),
         "rows": health.get("n_trades"), "source": "current_strategy_health.json", "stale": True},
    ]
    payload = {"generated_at": datetime.now().isoformat(timespec="seconds"), "latest_trade_date": latest,
               "target_trade_date": schemes.get("target_trade_date") or first_limit.get("next_trade_date") or "",
               "items": items, "stale": [x["key"] for x in items if x["stale"]]}
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"latest": latest, "stale": payload["stale"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
