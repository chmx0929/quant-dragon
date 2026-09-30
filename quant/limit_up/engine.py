#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙头战法引擎 —— 每日梯队快照生成器。

流程
----
1. 用 trade_cal 解析最近完成交易日（★ 不用 get_last_trade_date）
2. 拉取 limit_list_d（涨停明细） + kpl_list（题材标签） + stock_st（ST名单）
3. build_ladders 聚合题材梯队，标注龙头/中军/断层
4. market_overview 生成全市场情绪总览
5. 落盘 data/limit_up/ladder_<date>.json

用法
----
  python -m quant.limit_up.engine --date 20260929
  python -m quant.limit_up.engine              # 自动取最近完成交易日
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import LIMIT_UP_DIR  # noqa: E402
from datahub.adapters.tushare_adapter import TushareAdapter  # noqa: E402
from quant.limit_up.ladder import build_ladders, market_overview  # noqa: E402


def resolve_base_date(ts: TushareAdapter, today: str | None = None) -> str:
    today = today or datetime.now().strftime("%Y%m%d")
    return ts.resolve_base_date(today)


def run(date: str | None = None, save: bool = True) -> dict:
    ts = TushareAdapter()
    base = date or resolve_base_date(ts)
    print(f"[engine] 基准日 = {base}", file=sys.stderr)

    limits = ts.fetch_limit_up(base)
    kpl = ts.fetch_kpl(base)
    st = ts.get_st_codes(base)
    print(f"[engine] 涨停 {len(limits)} 只 / 题材标签 {len(kpl)} 条 / ST {len(st)} 只",
          file=sys.stderr)

    # 只保留主板非 ST（龙头战法核心池）
    from config.settings import MAIN_BOARD_PREFIX
    pool = []
    for r in limits:
        code = str(r.get("ts_code") or "")
        if code in st:
            continue
        num = code.split(".")[0]
        if num.startswith(MAIN_BOARD_PREFIX):
            pool.append(r)

    ladders = build_ladders(pool, kpl, st)
    overview = market_overview(pool, ladders)

    result = {
        "base_date": base,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "pool": "主板非ST",
        "overview": overview,
        "ladders": [
            {**l.health(), "dragon": l.dragon.name if l.dragon else "",
             "dragon_code": l.dragon.ts_code if l.dragon else "",
             "zhongjun": [r.name for r in l.zhongjun],
             "rows": [r.to_dict() for r in l.rows]}
            for l in ladders
        ],
    }

    if save:
        LIMIT_UP_DIR.mkdir(parents=True, exist_ok=True)
        out = LIMIT_UP_DIR / f"ladder_{base}.json"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        result["_file"] = str(out).replace("\\", "/")

    return result


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="YYYYMMDD，默认最近完成交易日")
    ap.add_argument("--no-save", action="store_true")
    args = ap.parse_args()

    r = run(date=args.date, save=not args.no_save)
    ov = r["overview"]
    print(json.dumps({
        "base_date": r["base_date"],
        "total_limit_up": ov["total_limit_up"],
        "board_distribution": ov["board_distribution"],
        "max_boards": ov["max_boards"],
        "highest_theme": ov["highest_theme"],
        "highest_stock": ov["highest_stock"],
        "ladder_state": ov["ladder_state"],
        "file": r.get("_file"),
        "top_themes": [
            {"theme": l["theme"], "count": l["limit_count"], "max_boards": l["max_boards"],
             "state": l["state"], "dragon": l["dragon"], "zhongjun": l["zhongjun"]}
            for l in r["ladders"][:8]
        ],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
