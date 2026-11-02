#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四条件对回测交易的**事后归因**（2026-11-03，含 PE 三年分位）。

为什么做这个而不是直接改回测
---------------------------
线上推荐 = 量价选票 × 四条件；回测 = 纯量价。
所以回测的 +98.48% 与"线上真实会推荐的票"之间缺一座桥。
**但先别改回测**：改选票口径要重建候选池/挂单计划、还要动缓存指纹，
成本高且容易引入前视偏差。先用**事后归因**回答一个更便宜的问题：

    如果把四条件套在已成交的 177 笔上，会筛掉多少？筛掉的那批贡献了多少收益？

四条件映射（线上口径）
--------------------
  A 现价在买区内 —— 挂单成交口径下天然成立，本报告不单独判定
  B ROE>0 且 归母净利>0        → `profit_ok`
  C 经营现金流净额>0           → `ocf_ok`
  D PE 三年分位 < 50           → `pe_ok`（PE(TTM) 在过去 750 交易日中位数以下）

★ 重要局限（必须连同结论一起读）
  - 这是**事后过滤**，不是重跑：被筛掉的票腾出的仓位不会去买别的票。
    真实"带过滤重跑"的结果会与这里不同（通常更好，因为空位由其他合格票填）。
  - PIT 对齐：财务用 `ann_date <= 成交日`；PE 用成交日**当天的收盘 PE**
    （收盘后才知道，属轻微保守，不构成前视）。
  - 样本量：已判定约 144 笔，分组后每组几十笔，结论只能看方向。

用法：python scripts/audit_fundamental_filter.py --from data/backtest/plangeom_xxx.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from datahub import fundamentals as FD          # noqa: E402
from scripts.backtest_ab_tx import _pro          # noqa: E402


def _stats(rets: list[float]) -> dict:
    if not rets:
        return {"n": 0}
    return {
        "n": len(rets),
        "win_pct": round(100 * sum(1 for x in rets if x > 0) / len(rets), 1),
        "mean_pct": round(statistics.fmean(rets) * 100, 3),
        "median_pct": round(statistics.median(rets) * 100, 3),
        "sum_pct": round(sum(rets) * 100, 1),
        "worst_pct": round(min(rets) * 100, 1),
        "best_pct": round(max(rets) * 100, 1),
    }


def _print_bucket(name: str, s: dict, share: str = "—") -> None:
    if not s.get("n"):
        print(f"{name:<14}{0:>6}")
        return
    print(f"{name:<14}{s['n']:>6}{share:>10}{s['win_pct']:>8.1f}"
          f"{s['mean_pct']:>9.3f}{s['median_pct']:>8.3f}{s['worst_pct']:>8.1f}"
          f"{s['sum_pct']:>10.1f}")


def main() -> int:
    ap = argparse.ArgumentParser(description="四条件事后归因（含 PE 三年分位）")
    ap.add_argument("--from", dest="src", required=True, help="带 trades 的回测产物 JSON")
    ap.add_argument("--out", default=str(ROOT / "data" / "backtest" / "fund_audit.json"))
    ap.add_argument("--refresh", action="store_true", help="强制重取财务/PE 数据")
    ap.add_argument("--no-pe", action="store_true", help="跳过 PE 条件（只测 ROE/净利/现金流）")
    a = ap.parse_args()

    src = Path(a.src)
    data = json.loads(src.read_text(encoding="utf-8"))
    res = (data.get("results") or [{}])[0]
    trades = res.get("trades") or []
    if not trades:
        print(f"[fund] {src.name} 里没有逐笔明细 —— 请用 --record-detail 重跑回测",
              file=sys.stderr)
        return 2

    by_code: dict[str, list[str]] = {}
    for t in trades:
        by_code.setdefault(t["code"], []).append(str(t["entry_date"]))
    codes = sorted(by_code)
    print(f"[fund] 交易 {len(trades)} 笔 / 涉及 {len(codes)} 只票；逐只取财务与 PE…",
          file=sys.stderr)

    pro = _pro()
    fin: dict[str, list[dict]] = {}
    pe: dict[str, dict[str, float]] = {}
    for i, c in enumerate(codes, 1):
        if c not in by_code:
            continue
        # 只为该股成交日取"最近 4 个季度末且 <= 成交日"的最小必要集合
        need: set[str] = set()
        for d in by_code[c]:
            need.update([p for p in FD.periods_back(8, end_year=int(d[:4]) + 1) if p <= d][:4])
        try:
            fin[c] = FD.fetch_one(pro, c, periods=sorted(need, reverse=True),
                                  refresh=a.refresh)
        except Exception as e:  # noqa: BLE001
            print(f"[fund] {c} 财务失败（{type(e).__name__}）⇒ fail-closed", file=sys.stderr)
            fin[c] = []
        if not a.no_pe:
            try:
                pe[c] = FD.fetch_pe(pro, c, refresh=a.refresh)
            except Exception as e:  # noqa: BLE001
                print(f"[fund] {c} PE 失败（{type(e).__name__}）⇒ fail-closed", file=sys.stderr)
                pe[c] = {}
        if i % 20 == 0:
            print(f"[fund]   {i}/{len(codes)}", file=sys.stderr)

    passed, only_pe_drop, other_drop, unknown = [], [], [], []
    for t in trades:
        rec = FD.latest_asof(fin.get(t["code"]) or [], str(t["entry_date"]))
        cond = FD.conditions(rec)
        pec = FD.pe_pct_3y(pe.get(t["code"]) or {}, str(t["entry_date"])) if not a.no_pe else None
        pe_ok = (pec is not None and pec < 50) if not a.no_pe else None
        row = dict(t, **cond, pe_pct=pec, pe_ok=pe_ok,
                   ann_date=(rec or {}).get("ann_date"))
        if cond["missing"] or (not a.no_pe and pec is None and cond["profit_ok"] and cond["ocf_ok"]):
            # 缺数据单列：不能混进"被筛掉"，否则把数据缺口说成策略结论
            unknown.append(row)
            continue
        base_ok = cond["profit_ok"] and cond["ocf_ok"]
        if base_ok and (pe_ok or a.no_pe):
            passed.append(row)
        elif base_ok and not pe_ok:
            only_pe_drop.append(row)
        else:
            other_drop.append(row)

    all_s = _stats([t["ret"] for t in trades])
    pass_s = _stats([t["ret"] for t in passed])
    pedrop_s = _stats([t["ret"] for t in only_pe_drop])
    drop_s = _stats([t["ret"] for t in other_drop])
    unk_s = _stats([t["ret"] for t in unknown])
    decided = len(passed) + len(only_pe_drop) + len(other_drop)

    tag = "仅 ROE/净利/现金流" if a.no_pe else "四条件（含 PE 三年分位）"
    print(f"\n=== 事后归因 · {tag} ===")
    print(f"{' subset':<14}{'笔数':>6}{'占已判定':>10}{'胜率%':>8}{'单笔均%':>9}"
          f"{'中位%':>8}{'最差%':>8}{'累计%':>10}")
    _print_bucket("全部", all_s)
    _print_bucket("通过", pass_s, f"{len(passed)/decided*100:.1f}%" if decided else "—")
    if not a.no_pe:
        _print_bucket("仅 PE 筛掉", pedrop_s,
                      f"{len(only_pe_drop)/decided*100:.1f}%" if decided else "—")
    _print_bucket("其他筛掉", drop_s, f"{len(other_drop)/decided*100:.1f}%" if decided else "—")
    _print_bucket("数据缺失", unk_s)
    print(f"\n已判定 {decided} 笔（占比以已判定为分母）；数据缺失 {len(unknown)} 笔不计入通过率")
    print(f"取数失败计数：{FD._FALLBACKS}")

    out = {"source": str(src), "n_trades": len(trades), "n_codes": len(codes),
           "with_pe": not a.no_pe,
           "all": all_s, "passed": pass_s, "only_pe_dropped": pedrop_s,
           "other_dropped": drop_s, "unknown": unk_s,
           "n_decided": decided, "missing_fin": len(unknown),
           "fetch_fallbacks": dict(FD._FALLBACKS),
           "note": "事后过滤，非重跑；PIT: 财务 ann_date<=成交日，PE 用成交日市盈率"}
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[fund] → {a.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
