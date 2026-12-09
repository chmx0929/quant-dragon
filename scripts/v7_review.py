#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按生产参数回放 v7 交易并汇总最近五个信号日的纸面台账。

回测参数来自 config.v7.as_backtest_args()。已平仓交易同时列示毛收益与扣除
往返交易成本、双边滑点后的净收益。日频净值按收盘估值并包含期末持仓。
纸面台账仅用于统计历史信号发布情况。报告写入 reports/v7-review-<date>.md。
"""
from __future__ import annotations

import argparse
import json
import pickle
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
           "--start", V7.HISTORY_START, "--end", end, "--warmup-mode", "live",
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
           "--exit-ma", str(a["exit_ma"]),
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
           # ★★ 2026-12-09（六规则下沉）：P01 六条规则已进内核 argparse，这六个键
           #   必须在这里同传 —— 否则复盘跑的是「内核默认值」而不是「P01 档案」，
           #   即本文件第 6 次「加了参数忘接下游」。selftest 的键全覆盖检查会直接红。
           "--max-hold", str(a["max_hold"]),
           "--trail-give", str(a["trail_give"]),
           "--entry-stock-ma-bull", str(a["entry_stock_ma_bull"]),
           "--entry-sector-ma-nonbear", str(a["entry_sector_ma_nonbear"]),
           "--exit-stock-trend-ma", str(a["exit_stock_trend_ma"]),
           "--exit-sector-trend-ma", str(a["exit_sector_trend_ma"]),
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
        return {"files": 0, "signals": 0, "empty": 0, "candidates": 0, "markets": []}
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
        end = a.end or max(str(k) for k in pickle.loads(cache.read_bytes()))
        res = run_backtest(end, cache, log)

    trades = res.get("trades") or []
    closed = [{"ret": float(t["ret"]) / 100.0, "exit_date": t.get("x"),
               "code": t.get("c"), "why": t.get("why"), "type": t.get("t")}
              for t in trades if t.get("why") != "期末"]
    s = summarize_closed(closed, a.n)
    f = funnel()
    if "open_positions" in res:
        open_pos = [{**t, "ret": (t["mark_px"] / t["entry_px"] - 1) * 100}
                    for t in res["open_positions"]]
    else:
        open_pos = [t for t in trades if t.get("why") == "期末"]
    floats = [float(t["ret"]) for t in open_pos]
    fl = round(statistics.fmean(floats), 2) if floats else None

    from config.fees import report_roundtrip_pct
    from engine.v7_index import SSE_PKL
    from scripts.v7_annual_benchmark import benchmark_returns
    from scripts.v7_nav import _load_mkt, build_nav
    meta = res.get("meta") or {}
    cost = report_roundtrip_pct(res)
    fee_note = f"往返成本 {cost:.5f}%，含双边滑点。" if cost is not None else "历史报告缺少往返成本记录。"
    lines = [f"# v7 每周复盘 {day}", "",
             "> 收益与期末持仓来自当期策略参数的历史回测。B 类信号次日开盘买入，"
             "最多满仓持有一只。毛收益按成交价格计算，净收益计入交易成本。" + fee_note,
             "> 最近五个信号日的候选数来自当时的纸面信号台账。", "",
             f"回测区间 {meta.get('start') or '20220104'} ~ {res.get('last_date')}｜已平仓 {len(closed)} 笔｜"
             f"已平仓累计 {res.get('cum')}%（毛） / {(str(round(float(res['net_cum']), 2)) + '%（净）') if res.get('net_cum') is not None else '—'}｜"
             f"已平仓毛回撤 {res.get('mdd')}%"]
    if "open_positions" in res and meta.get("cache") and cost is not None:
        nav = build_nav(trades, _load_mkt(ROOT / meta["cache"]), open_positions=res["open_positions"],
                        cost_pct=cost, start=meta.get("start"), end=meta.get("end"))
        if "error" not in nav:
            lines += ["", f"计入期末 {len(open_pos)} 笔持仓收盘估值，"
                       f"累计净收益 {nav['net_cum_pct']:+.2f}%，日频净值最大回撤 {nav['mdd_net_nav_pct']:.2f}%。"]
            try:
                with SSE_PKL.open("rb") as stream:
                    _, index_return, _ = benchmark_returns(nav["days"], pickle.load(stream))
                lines.append(f"同期上证价格指数（首日至末日收盘）{index_return:+.2f}%。")
            except (OSError, ValueError, EOFError, pickle.UnpicklingError) as exc:
                lines.append(f"同期上证价格指数暂缺（{exc}）。")
    lines += ["", f"## 最近 {a.n} 笔回测平仓交易（毛收益）", ""]
    if s.get("n", 0) == 0:
        lines += ["暂无已结算交易。", ""]
    else:
        lines += ["| 指标 | 数值 |", "|:--|--:|",
                  f"| 样本 | {s['n']} 笔 |",
                  f"| 胜率 | {s['win_rate']}% |",
                  f"| 平均每笔 | {s['mean']:+.3f}% |",
                  f"| 中位数 | {s['median']:+.3f}% |",
                  f"| 盈亏比 | {s['profit_factor'] if s['profit_factor'] is not None else '—'} |",
                  f"| 逐笔毛收益曲线最大回撤 | {abs(s['mdd']):.2f}% |",
                  f"| 最大连续亏损 | {s['worst_streak']} 笔 |",
                  f"| 最好/最差 | {s['best']:+.2f}% / {s['worst']:+.2f}% |", ""]
    lines += [f"按近 {s.get('n', 0)} 笔回测毛收益计算的仓位提示（未纳入上述回测）：{advice(s)}", "",
              "## 回测期末未平仓", ""]
    if open_pos:
        lines += ["| 代码 | 行业 | 类型 | 建仓日 | 复权建仓价 | 期末浮动毛收益 |", "|:--|:--|:--|:--|--:|--:|"]
        for t in open_pos:
            lines.append(f"| {t.get('c')} | {t.get('sector') or '—'} | {t.get('t') or '—'} | "
                         f"{t.get('d')} | {t.get('entry_px')} | {float(t.get('ret') or 0):+.2f}% |")
        lines += ["", f"- 数量：{len(open_pos)} 只；等权浮动：{fl if fl is not None else '—'}%"]
    else:
        lines += ["- 空仓（期末无未平仓头寸）"]
    lines += ["", "## 纸面信号台账（最近 5 个信号日）", "",
              f"- 信号日 {f['files']} 个：有候选 {f['signals']} 天 / 无候选 {f['empty']} 天；"
              f"候选合计 {f['candidates']} 只",
              f"- 市场状态：{' / '.join(str(x) for x in f['markets']) if f['markets'] else '—'}",
              "", "## 回测平仓主因", ""]
    exits = res.get("exits") or {}
    if exits:
        lines += ["| 原因 | 笔数 |", "|:--|--:|"]
        for k, v in sorted(exits.items(), key=lambda kv: -kv[1]):
            lines.append(f"| {k} | {v} |")
    else:
        lines.append("—")
    lines += ["", "## 回测分年（已平仓毛收益，按卖出年）", ""]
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
