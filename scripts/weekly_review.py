# -*- coding: utf-8 -*-
"""每周复盘：把“感觉”换成可核对的近 20 笔成绩单。

统计口径
--------
- 已结算：`data/live/track_state.json` 的 `closed`，按 `exit_date` 升序取最近 20 笔；
- 胜率、平均每笔、中位数、盈亏比（总盈利 / 总亏损）、最大连续亏损；
- 持仓：当前 `positions` 的数量与浮动盈亏（等权）；
- 推荐漏斗（近 5 个交易日）：盘前报告里 `buy_recommendations` / `watch_only` 数量、
  题材闸门拦截数。

仓位建议（只提示，不自动改配置）
--------------------------------
- 近 20 笔均值 < 0 或盈亏比 < 1 → “期望为负：暂停/半仓”
- 胜率 < 35% 且样本 ≥ 10 → “胜率过低：半仓”
- 近 20 笔净值回撤 > 8% → “暂停开新仓 / 降低仓位”
- 否则 → “维持 1/3”

产物：reports/weekly-review-<date>.md
"""
from __future__ import annotations

import argparse
import glob
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
STATE = ROOT / "data" / "live" / "track_state.json"


def summarize_closed(closed: list[dict], n: int = 20) -> dict:
    """纯函数：最近 n 笔已结算的统计。"""
    rows = sorted(closed, key=lambda x: str(x.get("exit_date") or ""))[-n:]
    # 台账字段是 net（扣费后）；旧记录可能叫 ret，两者都兼容
    rets = [float(x.get("ret", x.get("net", 0)) or 0) for x in rows]
    if not rets:
        return {"n": 0}
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    peak, mdd, nav = 1.0, 0.0, 1.0
    streak = worst_streak = 0
    for r in rets:
        nav *= 1 + r
        peak = max(peak, nav)
        mdd = min(mdd, nav / peak - 1)
        streak = streak + 1 if r <= 0 else 0
        worst_streak = max(worst_streak, streak)
    return {
        "n": len(rets),
        "win_rate": round(100 * len(wins) / len(rets), 1),
        "mean": round(100 * statistics.fmean(rets), 3),
        "median": round(100 * statistics.median(rets), 3),
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else None,
        "mdd": round(mdd * 100, 2),
        "worst_streak": worst_streak,
        "best": round(100 * max(rets), 2),
        "worst": round(100 * min(rets), 2),
    }


def advice(s: dict) -> str:
    if s.get("n", 0) < 5:
        return "样本不足（<5 笔）：只记录，不据此调仓"
    if s["mean"] < 0 or (s.get("profit_factor") is not None and s["profit_factor"] < 1):
        return "期望为负：暂停新开仓或半仓，先查执行/题材闸门"
    if s["win_rate"] < 35:
        return "胜率过低：半仓，等待样本恢复到 20 笔"
    if s["mdd"] < -8:
        return "回撤超 8%：暂停开新仓，等待信号质量恢复"
    # ★ 2026-12-06：原写死「1/3 单票仓位」，与 `MAX_POS=1`（**单只满仓**）直接矛盾
    #   —— 这是本项目反复出现的「同一常量下并存互斥结论」。改为从 config 推导。
    try:
        from config import v7 as _V7
        _pos = "1 只满仓（MAX_POS=1）" if int(_V7.MAX_POS) == 1 else f"最多 {_V7.MAX_POS} 只等权"
    except Exception:  # noqa: BLE001
        _pos = "按 config.MAX_POS"
    return f"维持现行仓位：{_pos}"


def funnel(days: int = 5) -> dict:
    files = sorted(glob.glob(str(ROOT / "reports" / "theme_pick_*_preopen.json")))[-days:]
    buy = watch = gated = missing = 0
    for f in files:
        try:
            d = json.loads(Path(f).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        buy += len(d.get("buy_recommendations") or [])
        watch += len(d.get("watch_only") or [])
        for th in (d.get("themes") or {}).values():
            gate = th.get("theme_gate") or {}
            # ★ 2026-11-14：数据缺失 ≠ 闸门拦截（旧版把两者都算成 gated）
            if gate.get("data_missing"):
                missing += 1
            elif gate.get("ok") is False:
                gated += 1
    return {"files": len(files), "buy": buy, "watch": watch,
            "theme_gate_blocked": gated, "theme_data_missing": missing}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="报告日期；默认今天")
    ap.add_argument("--n", type=int, default=20)
    a = ap.parse_args()
    day = a.date or datetime.now().strftime("%Y%m%d")
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    closed = state.get("closed") or []
    pos = state.get("positions") or []
    s = summarize_closed(closed, a.n)
    f = funnel()
    floats = [float(x.get("float_ret") or 0) for x in pos]
    fl = (round(100 * statistics.fmean(floats), 2) if floats else None)

    lines = [f"# 每周复盘 {day}", "",
             "## 近 20 笔已结算", ""]
    if s.get("n", 0) == 0:
        lines += ["暂无已结算交易。", ""]
    else:
        lines += ["| 指标 | 数值 |", "|:--|--:|",
                  f"| 样本 | {s['n']} 笔 |",
                  f"| 胜率 | {s['win_rate']}% |",
                  f"| 平均每笔 | {s['mean']:+.3f}% |",
                  f"| 中位数 | {s['median']:+.3f}% |",
                  f"| 盈亏比 | {s['profit_factor'] if s['profit_factor'] is not None else '—'} |",
                  f"| 净值回撤 | {s['mdd']:+.2f}% |",
                  f"| 最大连续亏损 | {s['worst_streak']} 笔 |",
                  f"| 最好/最差 | {s['best']:+.2f}% / {s['worst']:+.2f}% |", ""]
    lines += [f"**仓位建议**：{advice(s)}", "",
              "## 当前持仓", "",
              f"- 数量：{len(pos)} 只；等权浮动：{fl if fl is not None else '—'}%",
              "## 推荐漏斗（近 5 个盘前报告）", "",
              f"- 可下单 {f['buy']} 条 / 观察 {f['watch']} 条 / "
              f"题材闸门拦截 {f['theme_gate_blocked']} 个题材 / "
              f"数据缺失 {f.get('theme_data_missing', 0)} 个题材（不是策略结论）",
              "", "---", "",
              "风险提示：以上内容仅供研究参考，不构成投资建议。市场有风险，投资需谨慎。"]
    out = ROOT / "reports" / f"weekly-review-{day}.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"\n报告 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
