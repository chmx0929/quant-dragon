#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""中军扫描器 —— 从板块全成分股里找「压舱石」。

★ 关键：中军不看涨停名单，看**板块全成员**的市值+成交额+量价特征。

数据链路
--------
1. quant.limit_up.theme_ctx   题材上下文（成分股 + 当日全市场行情 + 涨停 + ST）
2. quant.limit_up.zhongjun    评分与研判
（find_ths_index / members_of 已拆到 quant.limit_up.ths_index，此处保留再导出以兼容旧调用）

用法
----
  python -m quant.limit_up.zhongjun_scan --theme 房地产 --date 20260929
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import CONCEPT_DIR, resolve_trade_date  # noqa: E402
from datahub.freeze import REFUSED_STATUSES, frozen_write_json  # noqa: E402
from quant.limit_up.theme_ctx import build as build_ctx  # noqa: E402
from quant.limit_up.ths_index import find_ths_index, members_of  # noqa: E402,F401
from quant.limit_up.zhongjun import find_zhongjun, zhongjun_verdict  # noqa: E402


def _pro():
    """取带限流的 pro（延迟导入）。"""
    from datahub.rate_limit import get_pro
    return get_pro()


def scan(theme_keyword: str, date: str, top_n: int = 3,
         ths_code: str | None = None) -> dict:
    """扫描某题材的中军。"""
    pro = _pro()
    ctx = build_ctx(pro, theme_keyword, date, ths_code=ths_code)
    if ctx.error == "no_index":
        return {"theme": theme_keyword, "error": "未找到匹配的同花顺题材指数",
                "candidates": [], "verdict": {"state": "无数据"}}
    if ctx.error == "no_members":
        return {"theme": theme_keyword, "error": f"{ctx.ths_code} 无成分股",
                "candidates": [], "verdict": {"state": "无数据"}}

    rows = []
    for _, r in ctx.m.iterrows():
        code = str(r["ts_code"])
        rows.append({
            "ts_code": code,
            "name": ctx.name_of(code),
            "float_mv": float(r.get("circ_mv") or 0) * 1e4,   # circ_mv 单位万元
            "amount": float(r.get("amount") or 0) * 1e3,      # amount 单位千元
            "pct_chg": float(r.get("pct_chg") or 0),
            "turnover_rate": float(r.get("turnover_rate") or 0),
        })

    cands = find_zhongjun(rows, ctx.limit_codes, top_n=top_n)
    verdict = zhongjun_verdict(cands)

    return {
        "theme": theme_keyword,
        "matched_index": {"code": ctx.ths_code, "name": ctx.ths_name,
                          "members": len(ctx.members)},
        "date": date,
        "candidates": [c.to_dict() for c in cands],
        "verdict": verdict,
    }


def main() -> int:
    """CLI：扫某题材的中军（`--theme` 必填，`--ths-code` 可直接钉定指数）。

    输出 JSON：候选清单 + 结论 `verdict`（纯展示，不参与选股闸门）。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--theme", required=True, help="题材关键词，如 房地产")
    ap.add_argument("--date", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日")
    ap.add_argument("--ths-code", default=None, help="直接指定同花顺指数代码")
    ap.add_argument("--top", type=int, default=3)
    args = ap.parse_args()

    # ★ 不再硬编码默认日期（纪律 13）；resolve_trade_date 返回元组，必须解包。
    args.date, _src = resolve_trade_date(args.date)

    r = scan(args.theme, args.date, top_n=args.top, ths_code=args.ths_code)
    CONCEPT_DIR.mkdir(parents=True, exist_ok=True)
    out = CONCEPT_DIR / f"zhongjun_{args.theme}_{args.date}.json"
    # ★ P1-2（2026-10-04）：接入内容冻结（同 stage.py 的理由）。
    _st, _det = frozen_write_json(out, r, label="zhongjun", artifact_date=args.date)
    if _st in REFUSED_STATUSES:
        print(f"[zhongjun] ⚠ 未写入（{_st}）—— 该日该题材已封存且内容不同；"
              f"旧内容已保留。确要覆盖请加 QUANT_FREEZE=0 重跑。", file=sys.stderr)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
