#!/usr/bin/env python3
"""离线比较 1/2/3 日低吸策略；只用训练期选持有期，留出期检验并允许空仓。"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import pickle
import sys
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import fees
from datahub.freeze import REFUSED_STATUSES, date_of, frozen_write_json, frozen_write_text
from quant.backtest.short_horizon import ShortConfig, build_signals, select_training, simulate
from scripts.build_portfolio_report import CSS, _svg


LIMITATIONS = [
    "历史题材使用当前成分，缺历史 ST/退市及涨跌停价表；幸存者偏差会影响绝对收益和相对排序。",
    "只验证量价题材确认与低吸规则，不含消息发现/阶段分类/买区挂单，不能等同线上主路径。",
    "公司行动以 pre_close 桥接、按等效再投资处理；不是实际股息到账/送转股份结算。",
    "日线开盘成交并非逐笔撮合：涨停开盘一律拒买、跌停开盘一律延卖，未模拟排队和部分成交。",
    "持有 1 日指入场后下一交易日开盘退出；停牌/跌停可能超过目标期限，尾部持仓单独披露。",
    "费用沿用 config/fees.py，额外滑点压力为每边 10bp；容量仅参考信号日成交额，非实际开盘深度。",
    "单次时间留出仅作初步证伪；不是前瞻实盘验证，不能证明最大收益或稳定超额收益。",
    "本次基准是现金 0%，未提供匹配区间指数基准，不能声称跑赢市场。",
    "交易日取行情与涨停缓存日期并集，没有独立交易日历；两份缓存同时缺失的日期仍可能漏检。",
]


def fingerprint(path: Path) -> dict:
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    return {"path": str(path.resolve()), "sha256": digest, "bytes": path.stat().st_size}


def run_research(days, market, limits, members, cfg, is_fraction=0.6,
                 min_trades=30, max_drawdown=15.0, min_limit=3):
    split = int(len(days) * is_fraction)
    if split < 30 or len(days) - split < 10:
        raise ValueError("训练段至少 30 日，留出段至少 10 日")
    signals, counts = build_signals(days, market, limits, members, min_limit)
    rows = []
    for hold in (1, 2, 3):
        config = replace(cfg, hold_days=hold)
        rows.append({"hold_days": hold,
                     "train": simulate(days, market, signals, config, 0, split),
                     "test": simulate(days, market, signals, config, split, len(days))})
    chosen = select_training([r["train"] for r in rows], min_trades, max_drawdown)
    selected_hold = chosen["config"]["hold_days"] if chosen else None
    selected_test = next((r["test"] for r in rows if r["hold_days"] == selected_hold), None)
    stress = []
    for hold in (1, 2, 3):
        stress_cfg = replace(cfg, hold_days=hold,
                             extra_slippage_bps=cfg.extra_slippage_bps + 10)
        stress.append({"hold_days": hold,
                       "test": simulate(days, market, signals, stress_cfg, split, len(days))})
    return {"schema": 1, "mode": "short_horizon_cash_reset_holdout",
            "period": [days[0], days[-1]], "n_days": len(days),
            "train_period": [days[0], days[split - 1]],
            "test_period": [days[split], days[-1]], "signal_counts": counts,
            "selection": {"hold_days": selected_hold,
                          "action": "research_only" if chosen else "cash",
                          "rule": "IS费用后收益>0、回撤和样本门槛通过、无未退出持仓；仅在IS择优，否则现金",
                          "selected_test_return_pct": selected_test["return_pct"] if selected_test else 0.0},
            "config": asdict(cfg), "protocol": {"is_fraction": is_fraction,
                "min_trades": min_trades, "max_drawdown_pct": max_drawdown,
                "min_theme_limits": min_limit, "horizons": [1, 2, 3],
                "train_test_reset": "独立现金启动，不带入窗口前信号，尾部预留完整持有期",
                "stress_extra_bps_per_side": 10},
            "results": rows, "stress": stress, "benchmark": {"cash_return_pct": 0.0},
            "deployable": False, "limitations": LIMITATIONS}


def render_report(result: dict) -> str:
    def fmt(value):
        return "—" if value is None else f"{value:.2f}"
    table_rows = []
    for row, stress in zip(result["results"], result["stress"]):
        tr, te, st = row["train"], row["test"], stress["test"]
        table_rows.append(f"<tr><td>{row['hold_days']} 日</td><td>{fmt(tr['return_pct'])}%</td>"
            f"<td>{fmt(te['return_pct'])}%</td><td>{fmt(te['max_drawdown_pct'])}%</td>"
            f"<td>{te['n_trades']}</td><td>{fmt(te['win_pct'])}%</td>"
            f"<td>{fmt(st['return_pct'])}%</td><td>{te['unresolved_positions']}</td></tr>")
    colors = ["#58a6ff", "#3fb950", "#d29922"]
    series = [(f"{r['hold_days']}日", [100 * x / r["test"]["config"]["capital"]
               for x in r["test"]["equity_curve"]], color)
              for r, color in zip(result["results"], colors)]
    selection = result["selection"]
    title = (f"训练期选中 {selection['hold_days']} 日；仅作研究观察"
             if selection["hold_days"] else "训练期没有通过门槛的方案，选择现金")
    limits = "".join(f"<li>{html.escape(s)}</li>" for s in result["limitations"])
    chart = _svg(series, result["results"][0]["test"]["dates"])
    train, test = result["train_period"], result["test_period"]
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>1–3 日选股验证</title>
<style>{CSS}</style><body><main class="wrap"><header><div class="kicker">QUANT DRAGON · SHORT HORIZON</div>
<h1>1–3 个交易日：费用后收益验证</h1><p class="sub">数据 {result['period'][0]}—{result['period'][1]} · {result['n_days']} 个交易日</p></header>
<div class="note"><b>{title}</b><p>训练期所选决策在留出期的收益：{fmt(selection['selected_test_return_pct'])}%。
下表同时展示全部期限，留出期表现不会回流到选型。部署状态：未通过验证。</p></div>
<h2>同口径比较</h2><p>训练：{train[0]}—{train[1]}；留出：{test[0]}—{test[1]}。
每段独立从现金启动。压力情景在基础费用之上，每边增加 10bp 滑点。</p>
<table><thead><tr><th>期限</th><th>训练收益</th><th>留出收益</th><th>留出回撤</th><th>已平仓</th>
<th>留出胜率</th><th>压力收益</th><th>未退出</th></tr></thead><tbody>{''.join(table_rows)}</tbody></table>
<h2>留出期净值</h2>{chart}
<h2>执行口径</h2><p>收盘筛选低吸候选、每题材确定性抽样一只，次日开盘买入，入场后第 1/2/3 个交易日开盘卖出。
买入按整手与实际最低佣金约束；预算使用前一收盘信息，成交量容量取信号日。开盘涨停不买，开盘跌停不卖。
不能退出的持仓继续计价，绝不假设末日强平成交。</p>
<h2>已修复的审计问题</h2><ul><li>已完成交易日解析按北京时间收盘边界回退。</li>
<li>旧样本外验证只用训练窗口收益和回撤；全期胜率不得作为训练门槛。</li>
<li>旧组合回测的一字跌停卖出约束覆盖止损、止盈和到期分支。</li></ul>
<h2>已知局限</h2><ul>{limits}</ul><footer>研究结果不构成投资建议，不保证收益。完整参数、输入与代码 SHA-256 见同名 JSON。</footer>
</main></body></html>"""


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("market", "limits", "members"):
        ap.add_argument(f"--{name}", required=True, type=Path, help="显式指定本项目可信本地缓存 pkl")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--capital", type=float, default=1_000_000)
    ap.add_argument("--max-positions", type=int, default=10)
    ap.add_argument("--capacity", type=float, default=0.01)
    ap.add_argument("--is-fraction", type=float, default=0.6)
    ap.add_argument("--min-trades", type=int, default=30)
    ap.add_argument("--max-drawdown", type=float, default=15.0)
    args = ap.parse_args()
    if args.out.suffix.lower() != ".json":
        ap.error("--out 必须以 .json 结尾，HTML 自动输出到同名文件")
    if (not 0 < args.is_fraction < 1 or args.min_trades < 1 or
            not math.isfinite(args.max_drawdown) or not 0 < args.max_drawdown <= 100):
        ap.error("训练比例、交易笔数或回撤门槛非法")
    cfg = ShortConfig(capital=args.capital, max_positions=args.max_positions, capacity=args.capacity)
    manifest, loaded = {}, {}
    for name in ("market", "limits", "members"):
        path = getattr(args, name)
        manifest[name] = fingerprint(path)
        with path.open("rb") as f:
            loaded[name] = pickle.load(f)
    days = sorted(set(loaded["market"]) | set(loaded["limits"]))
    if not days or any(not loaded["market"].get(day) or day not in loaded["limits"] for day in days):
        ap.error("行情/涨停表日期缺失或行情为空，不能静默删除交易日")
    print(f"[short] {len(days)} 日，构建历史可见信号", flush=True)
    result = run_research(days, loaded["market"], loaded["limits"], loaded["members"], cfg,
                          args.is_fraction, args.min_trades, args.max_drawdown)
    result["inputs"] = manifest
    result["code"] = [fingerprint(ROOT / p) for p in (
        "quant/backtest/short_horizon.py", "scripts/backtest_short_horizon.py",
        "scripts/backtest_ab_tx.py", "quant/screen/sampling.py", "config/fees.py", "config/settings.py")]
    result["fees"] = {k: getattr(fees, k) for k in
                       ("COMMISSION_RATE", "COMMISSION_MIN", "STAMP_TAX", "TRANSFER_FEE_SH", "SLIPPAGE")}
    now = datetime.now(timezone(timedelta(hours=8)))
    result["generated_at"] = now.isoformat(timespec="seconds")
    artifact_date = date_of(args.out) or now.strftime("%Y%m%d")
    status, _ = frozen_write_json(args.out, result, label="short-horizon-research", artifact_date=artifact_date)
    if status in REFUSED_STATUSES:
        return 3
    status, _ = frozen_write_text(args.out.with_suffix(".html"), render_report(result),
                                  label="short-horizon-report", artifact_date=artifact_date)
    if status in REFUSED_STATUSES:
        return 3
    for row in result["results"]:
        print(f"{row['hold_days']}日 IS={row['train']['return_pct']:+.2f}% "
              f"OOS={row['test']['return_pct']:+.2f}% DD={row['test']['max_drawdown_pct']:.2f}% "
              f"trades={row['test']['n_trades']}")
    print(json.dumps(result["selection"], ensure_ascii=False))
    print(f"[short] {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
