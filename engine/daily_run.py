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
          skip_news: bool = False, force_refreeze: bool = False) -> dict:
    """整条日更流水线：基准日 → 消息 → 涨停梯队 → 中军 → 题材选股 → 闸门判定 → 落盘。

    ★ 这是**旧版**全流程入口。线上 09:00 定时任务的唯一入口已换成
      `scripts/daily_panorama.py`（选股 + Tushare 个股研究 + 最终结论一体化），
      本函数保留用于手工复现与排障。
    ★ 任一环节失败不影响其它环节，但**闸门**会因此判不过 ⇒ 结论不出。
    """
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

    # 4) 题材解析（★ 2026-09-30 改造：涨停梯队 ∪ 政策/利好消息）
    #    此前只从 ladder 取前 3 个题材 ⇒ 政策利好对题材选择零影响，
    #    与项目初衷（因为政策或利好触发选股）不符。
    #    现在改为调用 engine.theme_pick.resolve_themes 统一解析（全项目唯一实现），
    #    并在输出里带上每个题材的来源与确认路径。
    # 回退用：与 theme_pick 同源实现（含题材名归一化），不要另写一份解析逻辑
    from engine.theme_pick import _ladder_themes as _ld_themes
    ladder_themes = _ld_themes(base, top=3)
    theme_meta: dict = {"by_theme": {}}
    if themes is None:
        try:
            from engine.theme_pick import resolve_themes
            themes, theme_meta = resolve_themes(
                base, source="both", news_top=3, ladder_top=3)
        except Exception as e:  # noqa: BLE001
            gate.add_gap(f"题材解析（含消息）失败，回退涨停梯队: {e}")
            themes = ladder_themes
    if not themes:
        themes = ladder_themes
    print(f"[daily] 题材 {len(themes)} 个（其中含消息驱动 "
          f"{sum(1 for t in themes if (theme_meta.get('by_theme',{}).get(t,{}) or {}).get('source')=='消息')} 个）",
          file=sys.stderr)

    zj = {}
    for th in themes:
        try:
            zj[th] = scan_zhongjun(th, base)
            zj[th]["theme_source"] = (theme_meta.get("by_theme", {}).get(th, {}) or {}).get("source", "涨停梯队")
            zj[th]["confirm_route"] = (theme_meta.get("by_theme", {}).get(th, {}) or {}).get("route", "涨停梯队")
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
    # ★ 内容冻结（2026-10-06，P1-E）：按日命名的运行结果属「已交付派生物」，
    #   跨日重跑不得静默改写。（`generated_at` 属 VOLATILE_KEYS，已自动剔除。）
    from datahub.freeze import REFUSED_STATUSES, frozen_write_json
    _st, _ = frozen_write_json(out, result, label="daily", artifact_date=base,
                               force=force_refreeze)
    if _st in REFUSED_STATUSES:
        print(f"[daily_run] ⚠ 未更新 {out.name}（{_st}）—— 已保留旧文件",
              file=sys.stderr)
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
    """CLI：跑完整日更流程，stdout 打 JSON 摘要，stderr 打全量结果路径。

    `--skip-news` 跳过消息抓取（纯量价口径）；`--force-refreeze` 才允许改写历史日产物。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="YYYYMMDD")
    ap.add_argument("--themes", default=None, help="逗号分隔的题材")
    ap.add_argument("--skip-news", action="store_true")
    ap.add_argument("--force-refreeze", action="store_true",
                    help="显式改写已封存的历史日产物（默认拒绝）")
    args = ap.parse_args()

    themes = [t.strip() for t in args.themes.split(",")] if args.themes else None
    r = daily(date=args.date, themes=themes, skip_news=args.skip_news,
              force_refreeze=args.force_refreeze)
    print(json.dumps(brief(r), ensure_ascii=False, indent=2))
    print(f"\n[daily] 全量结果 → {r['_file']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
