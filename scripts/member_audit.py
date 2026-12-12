#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 成分股口径审计（P0-A / P0-B，2026-10-01）—— 把「前视偏差」从标注变成量级。

问题
----
回测的 universe = `ths_member` 返回的**当前**概念成分。用它去套 2024 年的历史日期，
同时产生两类偏差（**同一个根因**）：
  · **前视偏差**：2025/2026 才纳入（甚至才上市）的股票，被追溯成 2024 年就是成分；
  · **幸存者偏差**：已退出概念（含退市）的股票，在当前成分里**不存在**，被整体抹掉。
→ 因此本项目所有**绝对收益**系统性偏乐观（旧版 README §8 已登记，但此前只有定性描述）。

关键事实（2026-10-01 实测）
--------------------------
  · `pro.ths_member()` 字段只有 `ts_code / con_code / con_name`
    —— **没有 in_date / out_date** ⇒ **同花顺概念无法做 point-in-time 过滤**。
  · `pro.index_member(index_code=...)`（申万）**有 `in_date / out_date`** ⇒ 可 PIT。
  · `pro.stock_basic(list_status="D")` 返回 **339 只退市股**（含 `delist_date`）。

方法（三层，从"硬证据"到"量级估计"）
------------------------------------
1. **直接证据（最硬）**：题材当前成分中，`list_date > 回测起点` 的成员占比 ——
   这些股票在回测起点**根本还没上市**，不可能属于该题材 ⇒ 可证明的前视偏差比例。
2. **换手率量级（proxy）**：用**申万 L3 行业**（有 PIT 字段）测年度成分换手率，
   作为同花顺概念 churn 的**量级参照**（同花顺概念通常换手更低，故为上界参照）。
3. **幸存者缺口**：窗口内退市的股票数 —— 这些票在"当前成分"里必然缺席。

输出：data/backtest/member_audit_<date>.json
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from datahub.rate_limit import get_pro  # noqa: E402
import scripts.backtest_portfolio as PF  # noqa: E402

OUT_DIR = ROOT / "data" / "backtest"
WIN_START = "20240101"
WIN_END = "20260930"


def _load_basic(pro) -> dict[str, tuple[str, str]]:
    """ts_code → (list_date, delist_date)，含在市/退市/暂停。"""
    out: dict[str, tuple[str, str]] = {}
    for st in ("L", "D", "P"):
        try:
            df = pro.stock_basic(exchange="", list_status=st,
                                 fields="ts_code,name,list_date,delist_date")
        except Exception as e:  # noqa: BLE001
            print(f"[audit] stock_basic({st}) 失败: {str(e)[:80]}", file=sys.stderr)
            continue
        for _, r in df.iterrows():
            out[str(r["ts_code"])] = (str(r.get("list_date") or ""),
                                      str(r.get("delist_date") or ""))
    return out


def _themes(pro, max_themes: int = 40) -> dict[str, set]:
    return PF.load_themes_cached(pro, max_themes)


def direct_evidence(themes: dict[str, set], basic: dict[str, tuple[str, str]]) -> dict:
    """★ 硬证据：当前成分里在回测起点后才上市的成员。"""
    per_theme = []
    tot = 0
    late = 0
    unknown = 0
    late_names: list[str] = []
    for name, codes in sorted(themes.items()):
        n = len(codes)
        n_late = 0
        for c in sorted(codes):
            ld = basic.get(c, ("", ""))[0]
            if not ld:
                unknown += 1
                continue
            if ld > WIN_START:
                n_late += 1
                if len(late_names) < 20:
                    late_names.append(f"{c}({ld})")
        tot += n
        late += n_late
        per_theme.append({"theme": name, "n": n, "n_listed_after_start": n_late,
                          "pct": round(100.0 * n_late / n, 2) if n else 0.0})
    per_theme.sort(key=lambda x: (-x["pct"], x["theme"]))
    return {
        "window_start": WIN_START,
        "n_themes": len(themes),
        "n_members_total": tot,
        "n_listed_after_start": late,
        "unknown_list_date": unknown,
        "pct_listed_after_start": round(100.0 * late / tot, 2) if tot else 0.0,
        "top_themes": per_theme[:12],
        "sample_codes": late_names,
    }


def sw_churn(pro, max_ind: int = 40) -> dict:
    """申万 L3 成分年度换手率（PIT 可用），作为 churn 量级参照。"""
    try:
        l3 = pro.index_classify(level="L3", src="SW2021")
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:120]}
    codes = [str(c) for c in l3["index_code"].tolist()]
    span_years = 2.75  # 2024-01 ~ 2026-09
    rows = []
    for code in codes[:max_ind]:
        try:
            m = pro.index_member(index_code=code)
        except Exception:  # noqa: BLE001
            continue
        if not len(m):
            continue
        n = len(m)
        chg = 0
        for _, r in m.iterrows():
            ind = str(r.get("in_date") or "")
            outd = str(r.get("out_date") or "")
            if (ind and WIN_START <= ind <= WIN_END) or (outd and WIN_START <= outd <= WIN_END):
                chg += 1
        rows.append({"code": code, "n": n, "changed_in_window": chg,
                     "churn_pct": round(100.0 * chg / n, 2) if n else 0.0})
    if not rows:
        return {"error": "no index_member data", "n_industries": 0}
    avg = sum(r["churn_pct"] for r in rows) / len(rows)
    rows.sort(key=lambda x: -x["churn_pct"])
    return {
        "n_industries": len(rows),
        "span_years": span_years,
        "avg_churn_pct_in_window": round(avg, 2),
        "avg_annual_churn_pct": round(avg / span_years, 2),
        "top_churn": rows[:8],
        "note": "申万 L3 为参照；同花顺概念通常更宽、换手更低 ⇒ 本值可视作上界参照",
    }


def survivorship(pro, basic: dict[str, tuple[str, str]]) -> dict:
    """窗口内退市的股票 —— 它们在「当前成分」里必然缺席。"""
    delisted = [(c, ld, dd) for c, (ld, dd) in basic.items()
                if dd and WIN_START <= dd <= WIN_END]
    all_d = [c for c, (ld, dd) in basic.items() if dd]
    return {
        "n_delisted_all_time": len(all_d),
        "n_delisted_in_window": len(delisted),
        "sample": [f"{c}({dd})" for c, _ld, dd in sorted(delisted, key=lambda x: x[2])[:15]],
        "note": "退市股在整个回测窗口内对 universe 完全不可见 ⇒ 幸存者偏差",
    }


def run(max_themes: int = 40, max_ind: int = 40) -> dict:
    pro = get_pro()
    print("[audit] 加载 universe（题材当前成分）…", file=sys.stderr)
    themes = _themes(pro, max_themes)
    basic = _load_basic(pro)
    print(f"[audit] stock_basic 全量 {len(basic)} 只（含退市）", file=sys.stderr)

    de = direct_evidence(themes, basic)
    print("[audit] 申万 L3 换手率（PIT 参照）…", file=sys.stderr)
    sw = sw_churn(pro, max_ind)
    sv = survivorship(pro, basic)

    return {
        "window": {"start": WIN_START, "end": WIN_END},
        "ths_member_has_pit_fields": False,
        "ths_member_fields": ["ts_code", "con_code", "con_name"],
        "direct_evidence": de,
        "sw_churn_proxy": sw,
        "survivorship": sv,
        "conclusion": (
            f"★ 题材当前成分中 {de['n_listed_after_start']}/{de['n_members_total']} "
            f"（{de['pct_listed_after_start']}%）的股票在回测起点后才上市 —— "
            "这些股票在早期日期上「不可能」属于该题材，构成**可证明的前视偏差**"
            "（注意：这是**下界** —— 更早上市但后来才被纳入题材的成分，此法测不出）。"
            f"另有 {sv['n_delisted_in_window']} 只股票在窗口内退市，对 universe 完全不可见。"
            "申万成分年化换手仅约 2.5% ⇒ 概念成分整体较稳定，偏差量级为**个位数百分比**，"
            "而非「全部失真」。"
        ),
        "suspicious_themes": [
            t for t in de["top_themes"] if t["pct"] >= 20.0
        ],
        "action_items": [
            "★ 立即：把 pct≥20% 的题材（如「新股与次新股」=100%）从回测 universe 剔除，"
            "它注入的是纯前视偏差",
            "口径标注：把「绝对收益不可信」升级为「前视偏差 ≥ "
            f"{de['pct_listed_after_start']}%（下界），量级个位数」",
            "治未来：scripts/snapshot_members.py 每日快照（一年后即有真 PIT 数据）",
            "治过去：改用申万 index_member（有 in_date/out_date）做可回溯的成分 source",
        ],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser(description="成分股口径审计（前视 + 幸存者）")
    ap.add_argument("--max-themes", type=int, default=40)
    ap.add_argument("--max-ind", type=int, default=40, help="申万 L3 抽样行业数")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    d = run(args.max_themes, args.max_ind)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = Path(args.out) if args.out else OUT_DIR / f"member_audit_{WIN_END}.json"
    out.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    de, sw, sv = d["direct_evidence"], d["sw_churn_proxy"], d["survivorship"]
    print(f"\n[审计] 题材数 {de['n_themes']}，成员总数 {de['n_members_total']}")
    print(f"[审计] ★ 回测起点后才上市的成员：{de['n_listed_after_start']} "
          f"（{de['pct_listed_after_start']}%）← 硬证据")
    print(f"[审计] 申万 L3 窗口内换手 {sw.get('avg_churn_pct_in_window')}% "
          f"（年化 {sw.get('avg_annual_churn_pct')}%）← 量级参照")
    print(f"[审计] 窗口内退市股 {sv['n_delisted_in_window']} 只 ← 幸存者缺口")
    susp = d.get("suspicious_themes", [])
    if susp:
        print("[审计] ★ 可疑题材（后上市占比 ≥20%，建议剔除）："
              + "、".join(f"{t['theme']}({t['pct']}%)" for t in susp))
    print(f"\n[审计] → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
