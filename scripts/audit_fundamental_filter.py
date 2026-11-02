#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四条件（ROE/净利/经营现金流）对回测交易的**事后归因**（2026-11-03）。

为什么做这个而不是直接改回测
---------------------------
线上推荐 = 量价选票 × 四条件；回测 = 纯量价。
所以回测的 +98.48% 与"线上真实会推荐的票"之间缺一座桥。
**但先别改回测**：改选票口径要重建候选池/挂单计划、还要动缓存指纹，
成本高且容易引入前视偏差。先用**事后归因**回答一个更便宜的问题：

    如果把四条件套在已成交的 177 笔上，会筛掉多少？筛掉的那批贡献了多少收益？

★ 重要局限（必须连同结论一起读）
  - 这是**事后过滤**，不是重跑：被筛掉的票腾出的仓位不会去买别的票。
    真实"带过滤重跑"的结果会与这里不同（通常更好，因为空位由其他合格票填）。
  - 只覆盖四条件里的**第 2、3 条**（ROE/净利、经营现金流）。
    「现价在买区内」在挂单成交口径下天然成立；「PE 三年分位<50」需要 3 年
    PE 日序列，当前权限下未实现，**故本报告不含 PE 条件**。
  - PIT 对齐用 `ann_date <= 成交日`；用成交日（而非信号日）是**保守**取法
    （只会多给一点信息，不会偷看未来）。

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


def main() -> int:
    ap = argparse.ArgumentParser(description="四条件事后归因（不含 PE 分位）")
    ap.add_argument("--from", dest="src", required=True, help="带 trades 的回测产物 JSON")
    ap.add_argument("--out", default=str(ROOT / "data" / "backtest" / "fund_audit.json"))
    ap.add_argument("--refresh", action="store_true", help="强制重取财务数据")
    a = ap.parse_args()

    src = Path(a.src)
    data = json.loads(src.read_text(encoding="utf-8"))
    res = (data.get("results") or [{}])[0]
    trades = res.get("trades") or []
    if not trades:
        print(f"[fund] {src.name} 里没有逐笔明细 —— 请用 --record-detail 重跑回测",
              file=sys.stderr)
        return 2

    codes = sorted({t["code"] for t in trades})
    print(f"[fund] 交易 {len(trades)} 笔 / 涉及 {len(codes)} 只票；"
          f"逐只取财务（有缓存可复用）…", file=sys.stderr)

    pro = _pro()
    fin: dict[str, list[dict]] = {}
    # ★ 只为每只票的成交日取"最小必要报告期集合"：最近 5 个季度末且 <= 成交日。
    #   再多也没用（PIT 只可能命中最新的那一期）。
    by_code: dict[str, list[str]] = {}
    for t in trades:
        by_code.setdefault(t["code"], []).append(str(t["entry_date"]))
    for i, c in enumerate(codes, 1):
        need: set[str] = set()
        for d in by_code[c]:
            # 每个成交日只需"最近 4 个季度末且 <= 该日"——更早的报告期不可能成为 PIT 最新值
            cand = [p for p in FD.periods_back(8, end_year=int(d[:4]) + 1) if p <= d][:4]
            need.update(cand)
        try:
            fin[c] = FD.fetch_one(pro, c, periods=sorted(need, reverse=True),
                                  refresh=a.refresh)
        except Exception as e:  # noqa: BLE001
            print(f"[fund] {c} 取数失败（{type(e).__name__}）⇒ 该票按 fail-closed 处理",
                  file=sys.stderr)
            fin[c] = []
        if i % 20 == 0:
            print(f"[fund]   {i}/{len(codes)}", file=sys.stderr)

    passed, dropped, unknown = [], [], []
    for t in trades:
        rec = FD.latest_asof(fin.get(t["code"]) or [], str(t["entry_date"]))
        c = FD.conditions(rec)
        row = dict(t, **c, ann_date=(rec or {}).get("ann_date"),
                   roe=None if not rec else rec.get("roe"),
                   ocf_yi=None if not rec or rec.get("ocf") is None
                   else round(rec["ocf"] / 1e8, 2))
        if c["missing"]:
            # ★ 缺数据单列：不能混进"被筛掉"，否则会低估通过率、把数据缺口说成策略结论
            unknown.append(row)
        elif c["profit_ok"] and c["ocf_ok"]:
            passed.append(row)
        else:
            dropped.append(row)

    all_s = _stats([t["ret"] for t in trades])
    pass_s = _stats([t["ret"] for t in passed])
    drop_s = _stats([t["ret"] for t in dropped])
    unk_s = _stats([t["ret"] for t in unknown])
    decided = len(passed) + len(dropped)

    print("\n=== 四条件事后归因（ROE/净利 + 经营现金流，不含 PE 分位）===")
    print(f"{' subset':<12}{'笔数':>6}{'占已判定':>10}{'胜率%':>8}{'单笔均%':>9}"
          f"{'中位%':>8}{'最差%':>8}{'累计%':>10}")
    rows = (("全部", all_s, None), ("通过", pass_s, len(passed)),
            ("被筛掉", drop_s, len(dropped)), ("数据缺失", unk_s, None))
    for name, s, n in rows:
        if not s.get("n"):
            print(f"{name:<12}{0:>6}")
            continue
        share = (f"{n/decided*100:.1f}%" if n is not None and decided else "—")
        print(f"{name:<12}{s['n']:>6}{share:>10}{s['win_pct']:>8.1f}"
              f"{s['mean_pct']:>9.3f}{s['median_pct']:>8.3f}"
              f"{s['worst_pct']:>8.1f}{s['sum_pct']:>10.1f}")
    print(f"\n已判定 {decided} 笔（占比以已判定为分母）；数据缺失 {len(unknown)} 笔不计入通过率")
    print(f"取数失败计数：{FD._FALLBACKS}")

    out = {"source": str(src), "n_trades": len(trades), "n_codes": len(codes),
           "all": all_s, "passed": pass_s, "dropped": drop_s, "unknown": unk_s,
           "n_decided": decided, "missing_fin": len(unknown),
           "fetch_fallbacks": dict(FD._FALLBACKS),
           "note": "事后过滤，非重跑；不含 PE 三年分位；PIT 用 ann_date<=成交日"}
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[fund] → {a.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
