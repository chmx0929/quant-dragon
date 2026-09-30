#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日全链路 runner —— 一条命令跑通龙头战法全流程。

流程
----
1. gate + trade_cal  → 确认基准日（★ 不用 get_last_trade_date）
2. news pipeline     → 政策/快讯抓取 + 利好利空标注 + 落盘
3. ladder engine     → 涨停梯队 + 龙头 + 断层诊断 + 落盘
4. zhongjun scan     → 对活跃题材扫描中军 + 落盘
5. gate check        → 事实闸门校验，fail-closed
6. summary           → 输出当日作战简报 JSON

用法
----
  python -m engine.daily_run                 # 自动基准日
  python -m engine.daily_run --date 20260929
  python -m engine.daily_run --themes 房地产,固态电池,PCB
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from datahub.adapters.tushare_adapter import TushareAdapter  # noqa: E402
from quant.gate.gate import Gate  # noqa: E402
from quant.limit_up.engine import run as run_ladder  # noqa: E402
from quant.limit_up.zhongjun_scan import scan as scan_zhongjun  # noqa: E402
from quant.news.pipeline import run as run_news  # noqa: E402


def daily(date: str | None = None, themes: list[str] | None = None,
          skip_news: bool = False) -> dict:
    t0 = time.time()
    ts = TushareAdapter()
    gate = Gate()

    # 1) 基准日
    base = date or ts.resolve_base_date(datetime.now().strftime("%Y%m%d"))
    gate.add("tushare", "trade_cal", 1, f"基准日={base}")
    print(f"[daily] 基准日 = {base}", file=sys.stderr)

    # 2) 消息
    news_summary = {}
    if not skip_news:
        try:
            # 直接传 tushare 口径的纯数字日期，pipeline 内部会归一化
            news_summary = run_news(date=base)
            gate.add("tushare", "news", news_summary.get("new", 0),
                     f"快讯落盘 {news_summary.get('new',0)} 条")
        except Exception as e:  # noqa: BLE001
            gate.add_gap(f"消息管道失败: {e}")

    # 3) 涨停梯队
    # ★ 健壮性：盘中运行时当日涨停尚未结算（limit_list_d 返回 0），
    #    此时自动回退到「最近一个真正产生过涨停的交易日」，避免产出空报告。
    ladder = run_ladder(date=base)
    if ladder["overview"]["total_limit_up"] == 0:
        fallback = ts.resolve_base_date(
            ts.prev_trade_date(base) or datetime.now().strftime("%Y%m%d"))
        fb = run_ladder(date=fallback)
        if fb["overview"]["total_limit_up"] > 0:
            print(f"[daily] {base} 涨停数据未结算（盘中），回退至 {fallback}",
                  file=sys.stderr)
            gate.add_gap(f"{base} 涨停数据未结算（盘中运行），梯队改用 {fallback}")
            base = fallback
            ladder = fb
    gate.add("tushare", "limit_list_d", ladder["overview"]["total_limit_up"], "涨停梯队")

    # 4) 中军扫描
    if themes is None:
        themes = [l["theme"].split("、")[0] for l in ladder["ladders"][:3]]
    zj = {}
    for th in themes:
        try:
            zj[th] = scan_zhongjun(th, base)
            gate.add("tushare", "ths_member", zj[th].get("matched_index", {}).get("members", 0),
                     f"{th} 成分股")
        except Exception as e:  # noqa: BLE001
            gate.add_gap(f"{th} 中军扫描失败: {e}")

    # 5) 闸门
    gated = gate.report(base, base_date_verified_by="trade_cal")

    result = {
        "base_date": base,
        "elapsed_sec": round(time.time() - t0, 1),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "gate": gated,
        "news": news_summary,
        "market": ladder["overview"],
        "ladders": ladder["ladders"][:6],
        "zhongjun": zj,
    }

    out = ROOT / "reports" / f"daily_{base}.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    result["_file"] = str(out).replace("\\", "/")
    return result


def brief(r: dict) -> dict:
    """作战简报（终端友好）。"""
    m = r["market"]
    return {
        "基准日": r["base_date"],
        "耗时": f"{r['elapsed_sec']}s",
        "闸门": "PASS" if r["gate"]["final_allowed"] else "FAIL",
        "闸门问题": r["gate"]["errors"] + r["gate"]["warnings"],
        "消息": {**r["news"].get("by_sentiment", {}), "新增": r["news"].get("new", 0)},
        "涨停总数": m["total_limit_up"],
        "最高板": f"{m['max_boards']}板 {m['highest_stock']}({m['highest_theme']})",
        "梯队状态": m["ladder_state"],
        "梯队分布": m["board_distribution"],
        "题材Top": [
            {"题材": l["theme"], "涨停数": l["limit_count"], "最高板": l["max_boards"],
             "龙头": l["dragon"], "状态": l["state"],
             "中军": l.get("zhongjun", [])}
            for l in r["ladders"][:5]
        ],
        "中军研判": {k: v.get("verdict", {}).get("state", "?") for k, v in r["zhongjun"].items()},
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="YYYYMMDD")
    ap.add_argument("--themes", default=None, help="逗号分隔的题材")
    ap.add_argument("--skip-news", action="store_true")
    args = ap.parse_args()

    themes = [t.strip() for t in args.themes.split(",")] if args.themes else None
    r = daily(date=args.date, themes=themes, skip_news=args.skip_news)
    print(json.dumps(brief(r), ensure_ascii=False, indent=2))
    print(f"\n[daily] 全量结果 → {r['_file']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
