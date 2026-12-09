#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""信号级存活面板：把「活过 D2」当成买点的即时评分，不必等卖出。

为什么要这个东西
----------------
2026-12-09 现算（156 笔）发现：策略的收益几乎全部由「买入后能不能活到第 3 个交易日」
决定 —— 按「卖出信号日 − 买入日」的交易日间隔重排：

    · 间隔 0（买入当日收盘就触发卖点）  37 笔，合计 −124.7pp，均值 −3.371%，胜率 **5.4%**
    · 间隔 1                            23 笔，−66.6pp
    · 间隔 2                            11 笔，−14.4pp
    · 间隔 ≥3                           85 笔，**+812.6pp**

而「由 `max_hold` 出场」的 73 笔合计 +812.1pp ⇒ 两者**只差 0.5pp**，本质是同一件事。
差别在于：`max_hold` 要等到卖出才知道，而「间隔 ≥ 3」在**买入后第 2 个交易日收盘**
就已经可判定（D0/D1/D2 都没触发卖点 ⇒ 卖点只能落在 D3 或更晚）。

⇒ 这给了一个**不需要等卖出**的标签：
    `survived = (卖出信号日 − 买入日) >= 3 个交易日`  ⇔  「活过 D2」
   把前向评估的等待期从「平均 2.83 个交易日 + 卖出确认」压到 **固定 2 个交易日**，
   并且**不涉及任何参数改动**，因此没有过拟合风险。

口径警告
--------
· 交易日间隔一律按本地行情缓存的交易日序列算，**不按自然日**（自然日会把周末算进去）；
· 标签只用「卖出信号日」，**不读卖出价** ⇒ 评价的是买点，不是卖点执行；
· 这是**事后统计**，不是可交易信号：面板只回答「这批买点的存活率是多少」，
  不回答「现在该不该买」。存活率低只说明买点质量差，不构成反向操作依据。

用法
----
    python scripts/v7_survival_panel.py                      # 基准 156 笔
    python scripts/v7_survival_panel.py --trades other.json  # 任意同结构台账
    python scripts/v7_survival_panel.py --live                # 当前持仓的 D2 状态
    python scripts/v7_survival_panel.py --json                # 只输出 JSON

退出码：0 正常；2 输入不可用。
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BASE = ROOT / "reports" / "v7_base_latest.json"
CACHE = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
OUT = ROOT / "reports" / "v7_survival_panel.json"
POS_FILE = ROOT / "data" / "live" / "v7_positions.json"
EXIT_HIST = ROOT / "reports" / "exit_v7_history"

# 判定「活过 D2」的间隔阈值（交易日）。★ 改这里等于改标签定义，必须同步 selftest。
SURVIVE_TDAYS = 3


def load_calendar() -> list[str]:
    """本地交易日序列（升序）。取行情缓存键，与回测/卖点判定同一来源。"""
    if not CACHE.exists():
        raise SystemExit(f"无行情缓存 {CACHE}")
    days = sorted(pickle.loads(CACHE.read_bytes()))
    if not days:
        raise SystemExit("行情缓存为空")
    return days


def tdays_between(entry: str, later: str, cal: list[str]) -> int | None:
    """两个日期之间的**交易日**间隔（later − entry）。任一日期不在日历内则 None。"""
    idx = {d: i for i, d in enumerate(cal)}
    a, b = idx.get(str(entry)), idx.get(str(later))
    return None if a is None or b is None else b - a


def label_rows(trades: list[dict], cal: list[str]) -> list[dict]:
    """给每笔交易打「活过 D2」标签。纯函数式：只读日期与收益，不读卖出价做判定。"""
    out = []
    for t in trades:
        entry = str(t.get("d") or "")
        sig = str(t.get("exit_signal_date") or t.get("x") or "")
        gap = tdays_between(entry, sig, cal)
        rules = [str(x) for x in (t.get("exit_rules") or [])]
        out.append({
            "code": t.get("c"), "entry": entry, "exit": str(t.get("x") or ""),
            "signal": sig, "interval_tdays": gap,
            "survived_d2": None if gap is None else bool(gap >= SURVIVE_TDAYS),
            "ret": float(t.get("ret") or 0.0),
            "why": t.get("why"), "sector": t.get("sector"),
            "rules": rules, "max_hold_exit": bool("max_hold" in rules),
        })
    return out


def _agg(rows: list[dict]) -> dict:
    """一组标签行的汇总。pp 一律用算术累加（与 docs 中 −124.7pp 等数字同口径）。"""
    live = [r for r in rows if r["survived_d2"] is not None]
    s = [r for r in live if r["survived_d2"]]
    d = [r for r in live if not r["survived_d2"]]

    def blk(g):
        if not g:
            return {"n": 0, "pp": 0.0, "mean": None, "median": None, "win": None}
        rets = sorted(x["ret"] for x in g)
        mid = rets[len(rets) // 2] if len(rets) % 2 else (rets[len(rets)//2-1] + rets[len(rets)//2]) / 2
        return {"n": len(g), "pp": round(sum(rets), 1), "mean": round(sum(rets) / len(g), 3),
                "median": round(mid, 3), "win": round(100 * sum(1 for x in rets if x > 0) / len(g), 1)}

    return {"n": len(live), "all": blk(live), "survived": blk(s), "died": blk(d),
            "survival_pct": round(100 * len(s) / len(live), 1) if live else None,
            "unlabeled": len(rows) - len(live)}


def panel(rows: list[dict]) -> dict:
    """全期 + 分年 + 与 max_hold 组的一致性。"""
    by_year: "OrderedDict[str, dict]" = OrderedDict()
    for y in sorted({r["entry"][:4] for r in rows if r["entry"]}):
        by_year[y] = _agg([r for r in rows if r["entry"][:4] == y])
    by_interval: "OrderedDict[str, dict]" = OrderedDict()
    for r in rows:
        if r["interval_tdays"] is None:
            continue
        k = str(r["interval_tdays"]) if r["interval_tdays"] < SURVIVE_TDAYS else f">={SURVIVE_TDAYS}"
        by_interval.setdefault(k, []).append(r)
    order = [str(i) for i in range(SURVIVE_TDAYS)] + [f">={SURVIVE_TDAYS}"]
    interval_tbl = OrderedDict((k, _agg(by_interval[k])) for k in order if k in by_interval)

    live = [r for r in rows if r["survived_d2"] is not None]
    s = [r for r in live if r["survived_d2"]]
    mh = [r for r in live if r["max_hold_exit"]]
    return {
        "label": f"survived_d2 = 卖出信号日 − 买入日 >= {SURVIVE_TDAYS} 个交易日（读数点：买入后第 2 个交易日收盘）",
        "full": _agg(rows), "by_year": by_year, "by_interval": interval_tbl,
        "consistency": {
            "survived_pp": round(sum(r["ret"] for r in s), 1),
            "max_hold_exit_pp": round(sum(r["ret"] for r in mh), 1),
            "survived_n": len(s), "max_hold_exit_n": len(mh),
            "overlap_n": sum(1 for r in s if r["max_hold_exit"]),
            "note": "存活组与 max_hold 组应几乎同一批票；差得大说明标签与卖点口径脱节",
        },
    }


def live_status(positions: list[dict], cal: list[str]) -> list[dict]:
    """当前持仓的 D2 状态：已活过 / 已死 / 尚未到期。

    只用 `exit_v7_history` 的收盘裁定，不读盘中信号（盘中已被 8 个变体否决）。
    """
    idx = {d: i for i, d in enumerate(cal)}
    hist: dict[str, dict] = {}
    if EXIT_HIST.exists():
        for p in sorted(EXIT_HIST.glob("????????.json")):
            try:
                hist[p.stem] = json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
    out = []
    for pos in positions:
        code = pos.get("code")
        entry = str(pos.get("entry_date") or "")
        ei = idx.get(entry)
        if ei is None:
            out.append({"code": code, "entry": entry, "state": "未知", "detail": "买入日不在行情日历内"})
            continue
        d2 = cal[min(ei + 2, len(cal) - 1)]
        # 在 [entry, d2] 的每个收盘裁定里找该批次是否已触发卖点
        killed = None
        covered = []
        for day in (d for d in cal[ei:] if d <= d2):
            rec = (hist.get(day) or {})
            for r in rec.get("positions") or []:
                if r.get("code") == code and str(r.get("entry_date")) == entry:
                    covered.append(day)
                    if r.get("action") == "sell" and killed is None:
                        killed = day
        if killed:
            state, detail = "已死", f"{killed} 收盘触发卖点（未活过 D2）"
        elif len(covered) >= 3:
            state, detail = "已活过 D2", f"{entry}～{d2} 三个收盘均未触发卖点 ⇒ 卖点只能落在 D3 或更晚"
        else:
            state, detail = "尚未到期", (f"仅覆盖 {len(covered)}/3 个收盘裁定"
                                       f"（缺 {[d for d in (d for d in cal[ei:] if d <= d2) if d not in covered]}）")
        out.append({"code": code, "entry": entry, "d2": d2, "state": state, "detail": detail})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="v7 信号级存活面板（活过 D2）")
    ap.add_argument("--trades", default=str(BASE), help="台账（v7_base_latest 结构）")
    ap.add_argument("--live", action="store_true", help="改看当前持仓的 D2 状态")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    cal = load_calendar()

    if a.live:
        pf = Path(POS_FILE)
        if not pf.exists():
            print(f"[存活] 无持仓文件 {pf} ⇒ 当前空仓", file=sys.stderr)
            return 2
        positions = (json.loads(pf.read_text(encoding="utf-8")) or {}).get("positions") or []
        rows = live_status(positions, cal)
        if a.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        else:
            print(f"【持仓 D2 状态】{len(rows)} 只")
            for r in rows:
                print(f"  {r['code']}（{r['entry']}）→ {r['state']}：{r['detail']}")
        return 0

    src = Path(a.trades)
    if not src.exists():
        print(f"[存活] 找不到 {src}", file=sys.stderr)
        return 2
    data = json.loads(src.read_text(encoding="utf-8"))
    trades = data.get("trades") or []
    if not trades:
        print("[存活] 台账无 trades", file=sys.stderr)
        return 2

    rows = label_rows(trades, cal)
    res = panel(rows)
    res["source"] = str(src)
    res["sector_hint"] = "存活率按买点质量解读；低存活率只说明买点差，不构成反向操作依据"

    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        f = res["full"]
        print(f"【信号级存活面板】{src.name}｜{f['n']} 笔（未打标 {f['unlabeled']}）")
        print(f"标签：{res['label']}\n")
        print(f"{'分组':<10}{'笔数':>5}{'胜率':>8}{'均值':>9}{'中位':>9}{'合计pp':>10}")
        for lbl, b in (("活过D2", f["survived"]), ("未活过", f["died"])):
            print(f"{lbl:<10}{b['n']:>5}{(b['win'] if b['win'] is not None else 0):>7.1f}%"
                  f"{(b['mean'] if b['mean'] is not None else 0):>+9.3f}%"
                  f"{(b['median'] if b['median'] is not None else 0):>+9.3f}%{b['pp']:>+10.1f}")
        print(f"\n全期存活率 {f['survival_pct']}%")
        print(f"\n{'间隔(交易日)':<14}{'笔数':>5}{'胜率':>8}{'均值':>9}{'合计pp':>10}")
        for k, b in res["by_interval"].items():
            a_ = b["all"]
            print(f"{k:<14}{a_['n']:>5}{(a_['win'] or 0):>7.1f}%"
                  f"{(a_['mean'] or 0):>+9.3f}%{a_['pp']:>+10.1f}")
        print(f"\n{'年份':<8}{'笔数':>5}{'存活率':>8}{'活过pp':>10}{'未活过pp':>11}")
        for y, b in res["by_year"].items():
            print(f"{y:<8}{b['n']:>5}{(b['survival_pct'] if b['survival_pct'] is not None else 0):>7.0f}%"
                  f"{b['survived']['pp']:>+10.1f}{b['died']['pp']:>+11.1f}")
        c = res["consistency"]
        print(f"\n一致性：存活组 {c['survived_n']} 笔 {c['survived_pp']:+.1f}pp ｜ "
              f"max_hold 出场 {c['max_hold_exit_n']} 笔 {c['max_hold_exit_pp']:+.1f}pp ｜ "
              f"重叠 {c['overlap_n']} 笔")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    if not a.json:
        print(f"\n产物：{OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
