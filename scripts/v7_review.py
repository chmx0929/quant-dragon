#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 每周复盘：把「感觉」换成可核对的成绩单。

与 `scripts/weekly_review.py`（旧系统口径）的区别
--------------------------------------------------
- 数据源：`data/live/paper_v7.json`（v7 信号台账）+ `research/rebuild/topdown_v9.py` 回测（与实盘同参数，
  命令行由 `config/v7.py::as_command()` 生成——**改参数只改 config，不要手改本文件里的命令**）
- 结算口径：B 类买点、每日最多 1 只、**满仓 100%**、次日开盘买、按 v7 卖点逐日退出、
  成本：**不计**（`config.COST=0`，毛收益；含成本对照见报告）
- 明确标注：这是**按规则的模拟盘**，不是实盘成交；不构成投资建议

产物：`reports/v7-review-<date>.md`
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from scripts.weekly_review import advice, summarize_closed  # noqa: E402

LIVE = ROOT / "data" / "live"
CACHE_DIR = ROOT / "data" / "backtest" / "cache"
LIVE_CACHE = CACHE_DIR / "marketx_live.pkl"
PAPER = LIVE / "paper_v7.json"
DATA_OUT = ROOT / "reports" / "v7_review_data.json"
PY = sys.executable


def _latest_cache() -> Path:
    if LIVE_CACHE.exists():
        return LIVE_CACHE
    files = sorted(CACHE_DIR.glob("marketx_20220104_*.pkl"))
    if not files:
        raise RuntimeError("无 marketx 缓存")
    return files[-1]


def run_backtest(end: str, cache: Path, log) -> dict:
    """用 `config/v7.py` 生成参数，保证复盘口径 = 实盘口径（禁止手写参数）。"""
    from config import v7 as V7
    a = V7.as_backtest_args()
    cmd = [PY, str(ROOT / "research" / "rebuild" / "topdown_v9.py"),
           "--start", V7.HISTORY_START, "--end", end,
           "--types", a["types"],
           "--pct-b", str(a["pct_b"]), "--pct-max", str(a["pct_max"]),
           "--vol-b", str(a["vol_b"]),
           "--entry-ma28", str(a["entry_ma28"]), "--align-mode", str(a["align_mode"]),
           "--concept-mode", str(a["concept_mode"]), "--concept-pool", a["concept_pool"],
           "--rank", a["rank"], "--sector-rank", a["sector_rank"],
           "--top-sector", str(a["top_sector"]), "--min-sec-ret5", str(a["min_sec_ret5"]),
           "--min-share-chg", str(a["min_share_chg"]), "--min-resonance", str(a["min_resonance"]),
           "--max-pos", str(a["max_pos"]), "--max-per-sec", str(a["max_per_sec"]),
           "--min-amt", str(a["min_amt"]), "--max-mv", str(a["max_mv"]),
           "--min-limit-up", str(a["min_limit_up"]),
           "--abort-open-gap", str(a["abort_open_gap"]),
           "--sec-weak-days", str(a["sec_weak_days"]),
           "--min-ma-valid", str(a["min_ma_valid"]),
           "--exit-sec-drop", str(a["exit_sec_drop"]),
           # ★ 2026-12-02：三个可选闸门显式传，不再依赖 topdown_v9 的 argparse 默认值
           #   （值与原默认一致：market_ma=7 / 0.0 / 0 ⇒ 复盘数字不变）
           "--market-ma", str(a["market_ma"]),
            "--market-gate", str(a["market_gate"]),
            "--sent-min", str(a["sent_min"]),
            "--sent-hold", str(a["sent_hold"]),
            "--sent-lag", str(a["sent_lag"]),
            "--mv-mode", str(a["mv_mode"]),
           "--market-amt-min-yi", str(a["market_amt_min_yi"]),
           "--min-list-days", str(a["min_list_days"]),
           "--stop-loss", str(a["stop_loss"]),
           # ★ 2026-12-03：二次上车买点参数。此处曾漏传 ⇒ 复盘跑成 109 笔 / +860.39%，
           #   而线上口径是 130 笔 / +1494.42%（end=20261202）。与 `as_command()` 同类事故，
           #   已由 selftest 的「as_backtest_args 键全覆盖」检查锁死。
           "--second-entry-days", str(a["second_entry_days"]),
        "--tail30-max", str(a["tail30_max"]),
           # ★ 2026-12-05 采纳：换手率/20日均换手上限（买点规则，默认为 3.0）。
           #   这是本文件第 4 次「加了参数忘接下游」的高危位 —— as_backtest_args 一旦
           #   多出键，此处与 as_command 都必须同改，否则 selftest 的键全覆盖检查会红。
           "--turn-ratio-max", str(a["turn_ratio_max"]),
           # ★ 2026-12-05（D10）：放量倍数参数化后必须在这里传 —— 否则复盘跑的是
           #   「config 默认值」而非「本次参数表」，与 as_command 静默分叉。
           "--dump-vol-mult", str(a["dump_vol_mult"]),
           "--exit-at-next-open", str(a["exit_at_next_open"]),
           # ★ 2026-12-05（D1）：竞价确认进回测内核。此处曾漏传 ⇒ 复盘跑成「竞价关」，
           #   与实盘（AUCTION_FILTER）口径不一致。已由 selftest 键全覆盖检查锁死。
           "--auction-max-gain", str(a["auction_max_gain"]),
           # ★ 2026-12-06 审查后（S1/S4/S5 研究开关）。默认 abs/""/-1 ⇒ 与现行等价；
           #   仍必须显式传，避免「config 改了、复盘没跟上」的第 5 次复发。
           "--pct-b-mode", str(a["pct_b_mode"]),
           "--pct-b-pctile", str(a["pct_b_pctile"]),
           "--disable-sell-rules", str(a["disable_sell_rules"]),
           "--hold-if-profit-above", str(a["hold_if_profit_above"]),
           "--exit-mode", "all",
           "--cache", str(cache), "--out", str(DATA_OUT)]
    log(f"[review] 回测：{' '.join(cmd[1:])}")
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=1800,
                       env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    if r.returncode != 0:
        raise RuntimeError(f"回测失败 rc={r.returncode}: {(r.stderr or '')[-500:]}")
    return json.loads(DATA_OUT.read_text(encoding="utf-8"))


def funnel(days: int = 5) -> dict:
    if not PAPER.exists():
        return {"files": 0, "signals": 0, "empty": 0, "candidates": 0}
    recs = json.loads(PAPER.read_text(encoding="utf-8")).get("records") or []
    recs = sorted(recs, key=lambda x: str(x.get("date")))[-days:]
    return {
        "files": len(recs),
        "signals": sum(1 for r in recs if (r.get("n_candidates") or 0) > 0),
        "empty": sum(1 for r in recs if (r.get("n_candidates") or 0) == 0),
        "candidates": sum(int(r.get("n_candidates") or 0) for r in recs),
        "markets": [r.get("market") for r in recs],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="报告日期；默认今天")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--end", default=None, help="回测截止日；默认行情缓存最新日")
    ap.add_argument("--no-run", action="store_true", help="复用 reports/v7_review_data.json")
    a = ap.parse_args()
    day = a.date or datetime.now().strftime("%Y%m%d")

    def log(msg: str) -> None:
        print(msg, flush=True)

    cache = _latest_cache()
    if a.no_run:
        if not DATA_OUT.exists():
            print("没有可复用的回测结果", file=sys.stderr)
            return 3
        res = json.loads(DATA_OUT.read_text(encoding="utf-8"))
    else:
        import pickle
        end = a.end or max(str(k) for k in pickle.loads(cache.read_bytes()))
        res = run_backtest(end, cache, log)

    trades = res.get("trades") or []
    closed = [{"ret": float(t["ret"]) / 100.0, "exit_date": t.get("x"),
               "code": t.get("c"), "why": t.get("why"), "type": t.get("t")}
              for t in trades]
    s = summarize_closed(closed, a.n)
    f = funnel()
    open_pos = [t for t in trades if t.get("why") == "期末"]
    floats = [float(t["ret"]) for t in open_pos]
    fl = round(statistics.fmean(floats), 2) if floats else None

    lines = [f"# v7 每周复盘 {day}", "",
             "> 口径：B 类买点、每日最多 1 只、满仓 100%、次日开盘买、按 v7 卖点退出；"
             "表内为**毛收益（COST=0）**，头部并列**净额**（全成本往返含双边滑点）。"
             "**模拟盘，不是实盘成交。**", "",
             f"回测区间：20220104 ~ {res.get('last_date')}｜样本 {res.get('n')} 笔｜"
             f"累计 {res.get('cum')}%（毛） / {(str(round(float(res['net_cum']), 2)) + '%（净）') if res.get('net_cum') is not None else '—'}｜"
             f"回撤 {res.get('mdd')}%｜同期上证 {res.get('buy_hold')}%", "",
             f"## 近 {a.n} 笔已结算", ""]
    if s.get("n", 0) == 0:
        lines += ["暂无已结算交易。", ""]
    else:
        lines += ["| 指标 | 数值 |", "|:--|--:|",
                  f"| 样本 | {s['n']} 笔 |",
                  f"| 胜率 | {s['win_rate']}% |",
                  f"| 平均每笔 | {s['mean']:+.3f}% |",
                  f"| 中位数 | {s['median']:+.3f}% |",
                  f"| 盈亏比 | {s['profit_factor'] if s['profit_factor'] is not None else '—'} |",
                  f"| 逐笔净值回撤 | {s['mdd']:+.2f}% |",
                  f"| 最大连续亏损 | {s['worst_streak']} 笔 |",
                  f"| 最好/最差 | {s['best']:+.2f}% / {s['worst']:+.2f}% |", ""]
    lines += [f"**仓位建议**：{advice(s)}", "",
              "## 当前持仓（期末未平仓）", ""]
    if open_pos:
        lines += ["| 代码 | 行业 | 类型 | 建仓日 | 建仓价 | 期末收益 |", "|:--|:--|:--|:--|--:|--:|"]
        for t in open_pos:
            lines.append(f"| {t.get('c')} | {t.get('sector') or '—'} | {t.get('t') or '—'} | "
                         f"{t.get('d')} | {t.get('entry_px')} | {float(t.get('ret') or 0):+.2f}% |")
        lines += ["", f"- 数量：{len(open_pos)} 只；等权浮动：{fl if fl is not None else '—'}%"]
    else:
        lines += ["- 空仓（期末无未平仓头寸）"]
    lines += ["", "## 推荐漏斗（最近 5 个信号日）", "",
              f"- 信号日 {f['files']} 个：有候选 {f['signals']} 天 / 空仓 {f['empty']} 天；"
              f"候选合计 {f['candidates']} 只",
              f"- 市场状态：{' / '.join(str(x) for x in f['markets']) if f['markets'] else '—'}",
              "", "## 卖出原因分布", ""]
    exits = res.get("exits") or {}
    if exits:
        lines += ["| 原因 | 笔数 |", "|:--|--:|"]
        for k, v in sorted(exits.items(), key=lambda kv: -kv[1]):
            lines.append(f"| {k} | {v} |")
    else:
        lines.append("—")
    lines += ["", "## 分年", ""]
    by_year = res.get("by_year") or {}
    if by_year:
        # ★ 2026-12-06：`by_year` 自 2026-12-04 起输出的是 `ret_pct`（年内复利，可串联）
        #   + `sum_pct`（逐笔算术和，仅对照），旧的 `pnl_pct` 字段已不存在。
        #   此处仍读 `pnl_pct` ⇒ 报告打印 "None%"（改了上游字段、下游没接的又一例）。
        lines += ["| 年份 | 笔数 | 年内复利 | （对照）逐笔算术和 |", "|:--|--:|--:|--:|"]
        for y, v in by_year.items():
            _r = v.get("ret_pct")
            if _r is None:
                _r = v.get("pnl_pct")
            _s = v.get("sum_pct")
            lines.append(f"| {y} | {v.get('n')} | "
                         f"{f'{_r:+.2f}%' if isinstance(_r, (int, float)) else '—'} | "
                         f"{f'{_s:+.2f}%' if isinstance(_s, (int, float)) else '—'} |")
    lines += ["", "---", "",
              "风险提示：以上内容仅供研究参考，不构成投资建议。市场有风险，投资需谨慎。"]
    out = ROOT / "reports" / f"v7-review-{day}.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines), flush=True)
    print(f"\n报告 → {out.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
