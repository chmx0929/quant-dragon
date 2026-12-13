# -*- coding: utf-8 -*-
"""旧题材模型回测报告，包含逐笔、资金曲线、分年分月和回撤持续期。P01 见 research.rebuild.p01_timing。

口径与 `scripts/excess_model.py` 完全一致（复权标签、三折 walk-forward、purge 3 日、
真实撮合、排除震荡市），区别是本脚本**保留逐笔交易与资金曲线**，用于回答
「这套系统到底跑得怎么样」，而不是只看一个累计收益数字。

运行：python scripts/backtest_report.py
产物：artifacts/backtest_report.json、reports/backtest-report-<date>.html
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B
import scripts.excess_model as EM
from config.strategy import EXEC_EXIT_MODE, EXEC_STOP_PCT, RANGE_SKIP_BUY
from quant.backtest.short_horizon import ShortConfig, simulate

FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261231")]


def load_panel(start=None, end=None, aux=None, horizons=None):
    end, _ = B.resolve_trade_date(end)
    if not start:
        caches = sorted(B.CACHE_DIR.glob("marketx_*.pkl"), key=lambda f: f.stem.split("_")[1])
        start = caches[0].stem.split("_")[1] if caches else "20240102"
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = B.TX.load_market(pro, days)
    lims = B.TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th = B.PF.load_themes_cached(pro, 40)
    hist = B.OF.build_hist_ohlc(mkt, days, set().union(*th.values()))
    plan = B.build_plans(days, mkt, lims, th, hist, 1, 3,
                         tp_mult=6.0, stop_mult=12.0, selector_mode="small")
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0],
                          end_date=days[-1]).sort_values("trade_date")
    idxmap = {str(r["trade_date"]): r for _, r in idx.iterrows()}
    regime = B.TX.market_regime(pro, days)
    rows = EM._build_rows(days, mkt, lims, th, hist, plan, idxmap, regime, aux=aux,
                          horizons=horizons)
    return days, mkt, idxmap, rows


def train_scores(rows, days, features):
    import numpy as np
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    scores, keys = {}, []
    for fname, tr_end, te_start, te_end in FOLDS:
        train = [k for k in rows if days[k] <= tr_end and days[k + 3] < te_start]
        test = [k for k in rows if te_start <= days[k] <= te_end]
        if len(train) < 50 or not test:
            continue
        X = np.asarray([[EM._safe(r[f]) for f in features] for k in train for r in rows[k]])
        y = np.asarray([r["excess"] for k in train for r in rows[k]])
        model = make_pipeline(StandardScaler(), Ridge(alpha=100.0)).fit(X, y)
        for k in test:
            scores[k] = model.predict(np.asarray([[EM._safe(r[f]) for f in features] for r in rows[k]]))
        keys.extend(test)
    return scores, keys


def max_dd_duration(curve, dates):
    """最长回撤持续：从峰值到恢复所经历的自然日。"""
    peak, peak_i, worst, worst_span = -1e9, 0, 0.0, 0
    start = None
    for i, v in enumerate(curve):
        if v >= peak:
            peak, peak_i, start = v, i, None
        else:
            if start is None:
                start = peak_i
            dd = (peak - v) / peak * 100
            if dd > worst:
                worst = dd
                worst_span = (datetime.strptime(dates[i], "%Y%m%d")
                              - datetime.strptime(dates[start], "%Y%m%d")).days
    return round(worst, 2), worst_span


def trade_stats(trades):
    rets = [t["ret"] * 100 for t in trades]
    wins = [x for x in rets if x > 0]
    losses = [x for x in rets if x <= 0]
    # 连续亏损
    streak = worst = 0
    for x in rets:
        streak = streak + 1 if x <= 0 else 0
        worst = max(worst, streak)
    return {
        "n": len(rets),
        "win": round(100 * len(wins) / len(rets), 2) if rets else None,
        "mean": round(statistics.fmean(rets), 3) if rets else None,
        "median": round(statistics.median(rets), 3) if rets else None,
        "best": round(max(rets), 2) if rets else None,
        "worst": round(min(rets), 2) if rets else None,
        "payoff": round(statistics.fmean(wins) / abs(statistics.fmean(losses)), 2)
                  if wins and losses else None,
        "avg_win": round(statistics.fmean(wins), 3) if wins else None,
        "avg_loss": round(statistics.fmean(losses), 3) if losses else None,
        "max_loss_streak": worst,
        "hold_days": round(statistics.fmean([t["hold_days"] for t in trades]), 2) if trades else None,
    }


def period_returns(curve, dates):
    """按自然年、自然月切分资金曲线收益。"""
    yearly, monthly = {}, defaultdict(float)
    base_y, base_m = {}, {}
    for v, d in zip(curve, dates):
        y, m = d[:4], d[:6]
        if y not in base_y:
            base_y[y] = v
        yearly[y] = (v / base_y[y] - 1) * 100
        if m not in base_m:
            base_m[m] = v
        monthly[m] = (v / base_m[m] - 1) * 100
    return ({k: round(v, 2) for k, v in yearly.items()},
            {k: round(v, 2) for k, v in monthly.items()})


def run_scheme(name, rows, days, mkt, keys, scores=None, baseline=False, skip_range=RANGE_SKIP_BUY):
    sig = EM._signals(rows, keys, scores, baseline=baseline, skip_range=skip_range)
    out = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000,
                                               max_positions=3,
                                               stop_pct=EXEC_STOP_PCT,
                                               exit_mode=EXEC_EXIT_MODE))
    lo = min(keys); hi = max(keys)
    curve = out["equity_curve"][lo:hi + 1]
    dates = days[lo:hi + 1]
    base = curve[0] if curve else 1
    curve = [v / base for v in curve]
    dd, dd_days = max_dd_duration(curve, dates)
    yearly, monthly = period_returns(curve, dates)
    return {
        "name": name, "n_signals": len(sig), **trade_stats(out["trades"]),
        # ★ 累计与回撤直接取撮合器返回值，避免「曲线截取 + 归一化」造成与
        #   excess_model 的口径差（实测会把 2025H1 从 +16.81% 算成 +13.16%）。
        "total": round(out["return_pct"], 2),
        "mdd": round(out["max_drawdown_pct"], 2), "mdd_days": dd_days,
        "curve": [round(v, 6) for v in curve], "dates": dates,
        "yearly": yearly, "monthly": monthly,
        "rejects": out.get("rejects") or {},
        "unresolved": out.get("unresolved_positions"),
    }


def benchmark(days, idxmap, dates):
    base = None
    curve = []
    for d in dates:
        c = float(idxmap[d]["close"]) if d in idxmap else None
        if c is None:
            curve.append(curve[-1] if curve else 1.0)
            continue
        if base is None:
            base = c
        curve.append(c / base)
    return {"name": "上证买入持有", "curve": [round(v, 6) for v in curve],
            "total": round((curve[-1] - 1) * 100, 2) if curve else None,
            "mdd": max_dd_duration(curve, dates)[0] if curve else None}


def svg_curve(series, width=980, height=300, pad=42):
    """多序列折线 SVG（净值，起点=1）。"""
    colors = ["#b91c1c", "#0b7285", "#b07d2b", "#64748b"]
    all_v = [v for s in series for v in s["curve"]]
    if not all_v:
        return ""
    lo, hi = min(all_v), max(all_v)
    rng = (hi - lo) or 1
    n = max(len(s["curve"]) for s in series)
    def xy(i, v):
        x = pad + i * (width - 2 * pad) / max(n - 1, 1)
        y = height - pad - (v - lo) / rng * (height - 2 * pad)
        return x, y
    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" role="img">',
             f'<rect x="0" y="0" width="{width}" height="{height}" fill="#fff"/>']
    for g in range(5):
        y = pad + g * (height - 2 * pad) / 4
        val = hi - g * rng / 4
        parts.append(f'<line x1="{pad}" y1="{y:.1f}" x2="{width-pad}" y2="{y:.1f}" stroke="#e8eef5"/>')
        parts.append(f'<text x="{pad-6}" y="{y+4:.1f}" font-size="10" fill="#94a3b8" text-anchor="end">{val:.2f}</text>')
    for s, c in zip(series, colors):
        pts = " ".join(f"{xy(i, v)[0]:.1f},{xy(i, v)[1]:.1f}" for i, v in enumerate(s["curve"]))
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{c}" stroke-width="2"/>')
    for i, (s, c) in enumerate(zip(series, colors)):
        parts.append(f'<rect x="{pad+i*150}" y="12" width="12" height="3" fill="{c}"/>')
        parts.append(f'<text x="{pad+i*150+16}" y="18" font-size="11" fill="#334155">{s["name"]}</text>')
    parts.append("</svg>")
    return "".join(parts)


def svg_drawdown(curve, width=980, height=170, pad=42):
    peak, dd = -1e9, []
    for v in curve:
        peak = max(peak, v)
        dd.append((v / peak - 1) * 100)
    lo = min(dd) if dd else -1
    n = len(dd)
    def xy(i, v):
        x = pad + i * (width - 2 * pad) / max(n - 1, 1)
        y = pad + (-v / (abs(lo) or 1)) * (height - 2 * pad)
        return x, y
    line = " ".join(f"{xy(i,v)[0]:.1f},{xy(i,v)[1]:.1f}" for i, v in enumerate(dd))
    area = f"{pad},{pad} " + line + f" {width-pad},{pad}"
    return (f'<svg viewBox="0 0 {width} {height}" width="100%" role="img">'
            f'<rect width="{width}" height="{height}" fill="#fff"/>'
            f'<polygon points="{area}" fill="#15803d22"/>'
            f'<polyline points="{line}" fill="none" stroke="#15803d" stroke-width="1.6"/>'
            f'<text x="{pad}" y="16" font-size="11" fill="#64748b">回撤（%，最低 {lo:.1f}%）</text></svg>')


def cls(v):
    return "pos" if (v or 0) > 0 else ("neg" if (v or 0) < 0 else "")


def pct(v, sign=True):
    if v is None:
        return "—"
    return f"{v:+.2f}%" if sign else f"{v:.2f}%"


def render_html(res, bench, out_path):
    ridge, call = res["ridge"], res["c_all3"]
    years = sorted(set(ridge["yearly"]) | set(call["yearly"]))
    months = sorted(ridge["monthly"])
    rows_fold = "".join(
        f'<tr><td>{f["name"]}</td><td>{f["n"]}</td><td>{f["win"]:.1f}%</td>'
        f'<td class="{cls(f["mean"])}">{pct(f["mean"])}</td>'
        f'<td class="{cls(f["total"])}">{pct(f["total"])}</td><td>{f["mdd"]:.1f}%</td></tr>'
        for f in res["by_fold"])
    rows_year = "".join(
        f'<tr><td>{y}</td><td class="{cls(ridge["yearly"].get(y))}">{pct(ridge["yearly"].get(y))}</td>'
        f'<td class="{cls(call["yearly"].get(y))}">{pct(call["yearly"].get(y))}</td>'
        f'<td class="{cls(bench["yearly"].get(y))}">{pct(bench["yearly"].get(y))}</td></tr>'
        for y in years)
    cells = "".join(
        f'<div class="mcell {cls(ridge["monthly"].get(m))}" title="{m}">{ridge["monthly"].get(m, 0):+.1f}</div>'
        for m in months)
    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>量化系统回测报告 · 2026-11-07</title>
<style>
body{{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;max-width:1120px;margin:0 auto;
padding:26px;background:#f6f8fb;color:#172033;line-height:1.7}}
h1{{font-size:26px;margin:0 0 6px}}h2{{font-size:19px;margin:28px 0 12px;border-bottom:1px solid #dbe3ec;padding-bottom:8px}}
.sub{{color:#64748b;font-size:13px;margin-bottom:18px}}
.hero,.card{{background:#fff;border:1px solid #dbe3ec;border-radius:12px;padding:20px;margin-bottom:16px}}
.hero{{border-left:5px solid #b91c1c}}
.grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px}}
.metric{{background:#fff;border:1px solid #dbe3ec;border-radius:10px;padding:14px}}
.metric b{{display:block;font-size:23px;margin-top:4px;color:#b91c1c}}
.metric .l{{font-size:12px;color:#64748b}}
table{{width:100%;border-collapse:collapse;background:#fff;font-size:13.5px}}
th,td{{padding:9px;border-bottom:1px solid #e5e7eb;text-align:right}}th:first-child,td:first-child{{text-align:left}}
th{{background:#eef2f7}}.pos{{color:#b91c1c;font-weight:700}}.neg{{color:#15803d;font-weight:700}}
.note{{background:#fff7ed;border-left:4px solid #f59e0b;padding:12px 16px;border-radius:6px;margin:14px 0;font-size:13px}}
.mgrid{{display:grid;grid-template-columns:repeat(12,1fr);gap:4px}}
.mcell{{font-size:10px;text-align:center;padding:4px 0;border-radius:4px;background:#f1f5f9}}
.mcell.pos{{background:#fee2e2;color:#b91c1c}}.mcell.neg{{background:#dcfce7;color:#15803d}}
.small{{font-size:12px;color:#64748b}}
@media(max-width:760px){{.grid{{grid-template-columns:1fr 1fr}}body{{padding:14px}}}}
</style></head><body>
<h1>量化系统回测报告</h1>
<div class="sub">干净口径：复权总收益标签 · 三折 walk-forward · 训练折 purge 3 日 · 真实撮合（整手/最低佣金/税费/0.15% 滑点/1% ADV 容量）· 排除震荡市 · 每日 1 只 · 持有 3 个交易日</div>
<div class="hero">
<h2>结论：样本外 22 个月累计 {pct(ridge['total'])}，最大回撤 {ridge['mdd']:.1f}%，但收益高度集中在 2025H2，2026 年只剩 {pct(ridge['yearly'].get('2026'))}</h2>
<p>同一口径下规则基线 c_all3 为 {pct(call['total'])} / 回撤 {call['mdd']:.1f}%；上证买入持有 {pct(bench['total'])} / 回撤 {bench['mdd']:.1f}%。
Ridge 的优势来自“少亏 + 右尾”，不是高胜率：胜率 {ridge['win']:.1f}%、盈亏比 {ridge['payoff']:.2f}。</p>
</div>
<div class="grid">
<div class="metric"><span class="l">样本外累计（费用后）</span><b>{pct(ridge['total'])}</b></div>
<div class="metric"><span class="l">最大回撤 / 持续</span><b>{ridge['mdd']:.1f}%</b><span class="l">{ridge['mdd_days']} 天</span></div>
<div class="metric"><span class="l">胜率 / 盈亏比</span><b>{ridge['win']:.1f}%</b><span class="l">盈亏比 {ridge['payoff']:.2f}</span></div>
<div class="metric"><span class="l">交易笔数 / 均笔净</span><b>{ridge['n']}</b><span class="l">均笔 {pct(ridge['mean'])}</span></div>
</div>
<h2>资金曲线（起点 = 1）</h2>
<div class="card">{svg_curve([ridge, call, bench])}</div>
<h2>回撤曲线（Ridge）</h2>
<div class="card">{svg_drawdown(ridge['curve'])}</div>
<h2>分折表现（样本外）</h2>
<table><thead><tr><th>折段</th><th>笔数</th><th>胜率</th><th>均笔净</th><th>累计净</th><th>最大回撤</th></tr></thead>
<tbody>{rows_fold}</tbody></table>
<h2>分年对比</h2>
<table><thead><tr><th>年份</th><th>Ridge + 排除震荡</th><th>c_all3 + 排除震荡</th><th>上证买入持有</th></tr></thead>
<tbody>{rows_year}</tbody></table>
<h2>Ridge 月度收益热力（%）</h2>
<div class="card"><div class="mgrid">{cells}</div>
<p class="small">红色为正、绿色为负（A 股习惯）。可见盈利集中在少数月份，多数月份接近零或为负。</p></div>
<h2>逐笔质量</h2>
<table><thead><tr><th>指标</th><th>Ridge</th><th>c_all3</th></tr></thead><tbody>
<tr><td>平均盈利 / 平均亏损</td><td class="pos">{pct(ridge['avg_win'])}</td><td class="pos">{pct(call['avg_win'])}</td></tr>
<tr><td>最大单笔盈利 / 亏损</td><td>{pct(ridge['best'])} / {pct(ridge['worst'])}</td><td>{pct(call['best'])} / {pct(call['worst'])}</td></tr>
<tr><td>中位数单笔</td><td>{pct(ridge['median'])}</td><td>{pct(call['median'])}</td></tr>
<tr><td>最长连续亏损</td><td>{ridge['max_loss_streak']} 笔</td><td>{call['max_loss_streak']} 笔</td></tr>
<tr><td>平均持仓天数</td><td>{ridge['hold_days']}</td><td>{call['hold_days']}</td></tr>
<tr><td>撮合拒绝</td><td colspan="2" class="small">{json.dumps(ridge['rejects'], ensure_ascii=False)}</td></tr>
</tbody></table>
<div class="note"><b>怎么读：</b>胜率不到五成、单笔中位数接近零，靠的是盈亏比约 {ridge['payoff']:.2f} 与少数右尾。
这意味着连续亏损是常态（最长 {ridge['max_loss_streak']} 笔），不能用“最近几笔都亏”判断系统失效。</div>
<h2>同口径对照</h2>
<table><thead><tr><th>方案</th><th>累计净</th><th>最大回撤</th><th>说明</th></tr></thead><tbody>
<tr><td><b>Ridge + 排除震荡（生产）</b></td><td class="pos">{pct(ridge['total'])}</td><td>{ridge['mdd']:.1f}%</td><td>本报告主口径</td></tr>
<tr><td>c_all3 + 排除震荡</td><td class="pos">{pct(call['total'])}</td><td>{call['mdd']:.1f}%</td><td>规则基线</td></tr>
<tr><td>LGBM 五种子集成 + 排除震荡</td><td class="pos">+24.8%</td><td>22.9%</td><td>同口径，未上线</td></tr>
<tr><td>PIT 全市场最佳（LGBM）</td><td class="pos">+45.7%</td><td>36.3%</td><td>去掉题材池，2026 转负</td></tr>
<tr><td>直接 LLM 选股（近期 120 日）</td><td class="neg">−12.8%</td><td>—</td><td>同池同价，跑输系统</td></tr>
<tr><td>上证买入持有</td><td class="pos">{pct(bench['total'])}</td><td>{bench['mdd']:.1f}%</td><td>同期基准</td></tr>
</tbody></table>
<h2>限制（必须一起看）</h2>
<ul class="small">
<li>题材池使用 2026-09-30 vintage 的当前成分快照，<b>含前视</b>；去掉前视的 PIT 全市场基线明显更差。</li>
<li>样本外仅 2025-01 至 2026-11，未覆盖完整牛熊；2026 年 Ridge 仅 {pct(ridge['yearly'].get('2026'))}。</li>
<li>每日只推 1 只，对池定义与单票运气高度敏感；回撤 {ridge['mdd']:.1f}% 意味着 100 万本金曾浮亏约 {ridge['mdd']:.0f} 万。</li>
<li>实盘还受滑点、流动性、涨跌停与执行延迟影响；回测不含分红到账与融券成本。</li>
</ul>
<p class="small"><b>风险提示：</b>以上内容仅供研究参考，不构成投资建议。市场有风险，投资需谨慎。</p>
</body></html>"""
    out_path.write_text(html, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    a = ap.parse_args()
    print("[1/4] 加载行情、题材与候选面板…", flush=True)
    days, mkt, idxmap, rows = load_panel(a.start, a.end)
    print(f"      研究集 {len(rows)} 日 / {sum(len(v) for v in rows.values())} 候选", flush=True)
    print("[2/4] 三折训练 Ridge…", flush=True)
    scores, keys = train_scores(rows, days, EM.FEATURES_PROD)
    print(f"      测试日 {len(keys)}，purge 3 日", flush=True)
    print("[3/4] 真实撮合并保留逐笔…", flush=True)
    ridge = run_scheme("Ridge + 排除震荡", rows, days, mkt, keys, scores, skip_range=True)
    call = run_scheme("c_all3 + 排除震荡", rows, days, mkt, keys, baseline=True, skip_range=True)
    bench = benchmark(days, idxmap, ridge["dates"])
    bench_yearly, _bench_monthly = period_returns(bench["curve"], ridge["dates"])
    bench["yearly"] = bench_yearly
    by_fold = []
    for fname, _tr, te_start, te_end in FOLDS:
        kk = [k for k in keys if te_start <= days[k] <= te_end]
        r = run_scheme(f"Ridge · {fname}", rows, days, mkt, kk, scores, skip_range=True)
        by_fold.append({"name": fname, "n": r["n"], "win": r["win"], "mean": r["mean"],
                        "total": r["total"], "mdd": r["mdd"]})
        print(f"      {fname}: {r['total']:+.2f}% / MDD {r['mdd']:.1f}%", flush=True)
    print("[4/4] 输出报告…", flush=True)
    ts = datetime.now().strftime("%Y%m%d")
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "period": [ridge["dates"][0], ridge["dates"][-1]],
           "ridge": {k: v for k, v in ridge.items() if k not in ("curve", "dates")},
           "c_all3": {k: v for k, v in call.items() if k not in ("curve", "dates")},
           "benchmark": {k: v for k, v in bench.items() if k != "curve"},
           "by_fold": by_fold,
           "curves": {"dates": ridge["dates"], "ridge": ridge["curve"],
                      "c_all3": call["curve"], "sse": bench["curve"]}}
    (ROOT / "artifacts" / "backtest_report.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    html = ROOT / "reports" / f"backtest-report-{ts}.html"
    render_html({"ridge": ridge, "c_all3": call, "by_fold": by_fold}, bench, html)
    print("结果 → artifacts/backtest_report.json")
    print(f"报告 → {html.relative_to(ROOT)}")
    print(f"\nRidge: 累计 {ridge['total']:+.2f}% | MDD {ridge['mdd']:.2f}%/{ridge['mdd_days']}天 "
          f"| 胜率 {ridge['win']:.1f}% | 盈亏比 {ridge['payoff']:.2f} | {ridge['n']} 笔")
    return 0


if __name__ == "__main__":
    sys.exit(main())
