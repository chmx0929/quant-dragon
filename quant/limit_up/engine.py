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
from datahub.freeze import REFUSED_STATUSES, frozen_write_json  # noqa: E402
from quant.limit_up.ladder import build_ladders, market_overview  # noqa: E402


def resolve_base_date(ts: TushareAdapter, today: str | None = None) -> str:
    """基准日 = 数据里**真实存在**的最近已完成交易日（委托适配器用 trade_cal 确认）。

    ★ 必须带 `today` 注入点：盘前/周末跑时要回退到上一交易日，而单测需要固定时钟。
    """
    today = today or datetime.now().strftime("%Y%m%d")
    return ts.resolve_base_date(today)


def run(date: str | None = None, save: bool = True,
        force_refreeze: bool = False) -> dict:
    """跑一天：涨停梯队 + 题材标签 + ST 剔除 → 主板池 → 梯队结构 → 冻结落盘。

    返回 `{"base_date", "overview", "ladders", ...}`；`save=True` 且跨日改写被拒时，
    `"_file"` 指向**旧文件**且结果里带拒写状态（见 `REFUSED_STATUSES`），
    调用方不要把它当成「本次已写入」。
    """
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

    # 与 check_data/check_freshness 的内容门一致：空池不能作为成功快照封存。
    # 返回内容供 daily_run 显式处理，但不写文件，不留一份将被跨日锁死的空产物。
    if not pool:
        result["_validation"] = {"ok": False, "reason": "主板非ST涨停池为空，数据未就绪或无可用信号"}
        print(f"[engine] {base} 空梯队：不落盘，请核对交易日和上游数据", file=sys.stderr)
        return result

    if save:
        LIMIT_UP_DIR.mkdir(parents=True, exist_ok=True)
        out = LIMIT_UP_DIR / f"ladder_{base}.json"
        # ★ 内容冻结（2026-10-03）：该交易日的梯队一旦落盘并跨日，就不许被重跑
        #   静默改写 —— 实测 20260930 的 ladder 被后来的重跑覆盖过，
        #   连带 theme_pick 与 playbook 一起变（13 只 → 14 只）。
        st, det = frozen_write_json(out, result, label="ladder",
                                    artifact_date=base, force=force_refreeze)
        result["_freeze"] = {"status": st, **det}
        if st not in REFUSED_STATUSES:
            result["_file"] = str(out).replace("\\", "/")
        else:
            print(f"[engine] ⚠ ladder_{base}.json 未更新（{st}）—— 已保留旧文件；"
                  f"确要改写请加 --force-refreeze", file=sys.stderr)

    return result


def main() -> int:
    """CLI：跑一天梯队并把**摘要**打到 stdout（JSON，供推送原样粘贴）。

    `--no-save` 只算不落盘；`--force-refreeze` 才允许改写已封存的历史日。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="YYYYMMDD，默认最近完成交易日")
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--force-refreeze", action="store_true",
                    help="强制改写已封存（跨日）的交易日的 ladder（默认拒绝）")
    args = ap.parse_args()

    r = run(date=args.date, save=not args.no_save,
            force_refreeze=args.force_refreeze)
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
    return 3 if r.get("_validation", {}).get("ok") is False else 0


if __name__ == "__main__":
    sys.exit(main())
