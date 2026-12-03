# -*- coding: utf-8 -*-
"""概念板块涨停梯队：龙头 / 中军 / 连板结构。

数据源：`kpl_list`（开盘啦，含 `theme` 概念标签与 `status` 连板状态）。
输出：`artifacts/concept_ladder.json`

用法
----
  E:/anaconda3/python.exe scripts/concept_ladder.py                  # 自动取最近已完成交易日
  E:/anaconda3/python.exe scripts/concept_ladder.py --date 20261113  # 指定信号日（复盘）

口径
----
- 按 `theme` 字段以 `、,，;；/|` 切分，一票可属多概念
- 每个概念：涨停家数、最高连板、龙头（最高板的股）、2 板以上家数
- 排序：最高连板 desc → 涨停家数 desc
- 只保留涨停 ≥ 2 家的概念（单票概念噪声大）

★ 2026-11-14 修 P0「日期写死」：
  旧版把 `trade_date="20261109"` 与 `day="20261109"` 直接写在函数体里，且没有 `--date`。
  每日 08:05 的自动化照常 exit 0、产物照常生成 ⇒ `artifacts/concept_ladder.json` 的 `date`
  永远是 20261109，报告里的「最高板 / 涨停家数」是**两周前的快照**（2026-11-12 记录为
  「T-2 偏移」，实为写死）。现在：
    1. 日期走全项目唯一实现 `config.settings.resolve_trade_date()`（不传则取最近已完成交易日）；
    2. `kpl_list` 当日未出时回退前一交易日，并把 `fell_back` / `date_source` 写进产物；
    3. 顺手删掉 4 次「取数但从未使用」的调用（daily_basic / daily ×2 / 30 日区间），
       每次运行省 4 个 tushare 配额、且不再拉全市场日线。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config.settings import resolve_trade_date  # noqa: E402

OUT = ROOT / "artifacts" / "concept_ladder.json"

_SPLIT = re.compile(r"[、,，;；/|]")


def _boards(status: str) -> int:
    """'首板' -> 1, '2连板' -> 2, '3天2板' -> 2"""
    s = str(status or "")
    m = re.search(r"(\d+)\s*连板", s)
    if m:
        return int(m.group(1))
    m = re.search(r"\d+\s*天\s*(\d+)\s*板", s)
    if m:
        return int(m.group(1))
    return 1 if "首板" in s else 0


def _fetch_kpl(pro, day: str):
    """取 `day` 的涨停原因；当日未出则回退最近 2 个交易日。

    返回 (DataFrame, 实际日期, 是否回退)。全部为空时返回 (None, day, False)。
    """
    k = pro.kpl_list(trade_date=day)
    if k is not None and len(k):
        return k, day, False
    cal = pro.trade_cal(exchange="SSE", end_date=day, is_open="1")
    prev = sorted(str(x) for x in cal["cal_date"] if str(x) < day)[-2:]
    for d in reversed(prev):
        k = pro.kpl_list(trade_date=d)
        if k is not None and len(k):
            return k, d, True
    return None, day, False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="信号日 YYYYMMDD；默认最近已完成交易日")
    ap.add_argument("--top", type=int, default=8, help="保留前 N 个概念（默认 8）")
    args = ap.parse_args()

    from datahub.rate_limit import get_pro
    pro = get_pro()
    try:
        day, source = resolve_trade_date(args.date)
    except RuntimeError as e:
        print(f"[ladder] {e}", file=sys.stderr)
        return 2

    k, used_day, fell_back = _fetch_kpl(pro, day)
    if k is None or not len(k):
        print(f"[ladder] {day} 及前两个交易日均无涨停原因数据", file=sys.stderr)
        return 2
    if fell_back:
        print(f"[ladder] {day} 的 kpl_list 尚未发布 ⇒ 回退 {used_day}", file=sys.stderr)

    agg: dict[str, dict] = defaultdict(lambda: {"n": 0, "max_b": 0, "leader": "", "ge2": 0})
    for _, r in k.iterrows():
        b = _boards(r.get("status"))
        if b <= 0:
            continue
        for th in {x.strip() for x in _SPLIT.split(str(r.get("theme") or "")) if x.strip()}:
            a = agg[th]
            a["n"] += 1
            if b >= 2:
                a["ge2"] += 1
            if b > a["max_b"]:
                a["max_b"] = b
                a["leader"] = str(r.get("name") or "")

    rows = [{"theme": t, **v} for t, v in agg.items() if v["n"] >= 2]
    rows.sort(key=lambda x: (-x["max_b"], -x["n"]))
    top = rows[:max(0, args.top)]

    # ★ 2026-11-10：中军暂不计算 —— 同花顺概念成分股是宽口径，
    #   无 β 过滤会选出雅戈尔（冰雪产业）/ 中国电信（商业航天）等无关大盘股。
    #   待补「分日拉 20 日行情 → 算 β≥0.4」后再启用。
    for x in top:
        x["mid"] = ""

    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {"date": str(used_day), "requested_date": str(day),
               "date_source": source, "fell_back": bool(fell_back),
               "n_themes": len(rows), "top": top}
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    for x in top[:5]:
        print(f"{x['theme']}  涨停{x['n']}家  最高{x['max_b']}板  龙头{x['leader']}  "
              f"中军{x.get('mid') or '—'}  2板+{x['ge2']}家")
    print(f"[ladder] {used_day} → {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
