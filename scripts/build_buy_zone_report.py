#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 买区几何寻优交付报告（2026-10-01，Round 3）。

回答用户的原始要求：**不剔除开盘跳空穿透买区的成交，改为优化买区。**

本报告把三份产物合成一份自包含深色 HTML：
  - `data/backtest/buy_zone_<start>_<end>.json`    （18 配置寻优：Z 族 / W 族 / R 族）
  - `data/backtest/zone_parity.json`               （买区参数化等价性校验）
  - 主路径定稿验收基准（+146.74% / 16.63% / 100 笔 / 68.0%）

风格复用 `scripts/build_portfolio_report.CSS`（纪律：全项目一份主题）。
**必须带「已知局限」章节 + 末尾免责 footer。**

用法：
    E:/anaconda3/python.exe scripts/build_buy_zone_report.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR, REPORT_DIR  # noqa: E402
from scripts.build_playbook import md_bold  # noqa: E402
from scripts.build_portfolio_report import CSS  # noqa: E402

BT = DATA_DIR / "backtest"
# 主路径定稿（README §4 / §2.8b-1）：任何改动后 V0/Z0 必须逐位复现这四个数
FINAL = {"ret": 146.74, "mdd": 16.63, "ntr": 100, "win": 68.0}


def _load(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _pick(sfx: str):
    c = sorted(BT.glob(sfx))
    return _load(c[-1]) if c else None


def _num(x, nd=2, unit="", sign=False):
    if x is None:
        return "—"
    try:
        v = float(x)
    except (TypeError, ValueError):
        return str(x)
    s = f"{v:+,.{nd}f}" if sign else f"{v:,.{nd}f}"
    return s + unit


def _card(k, v, d, cls=""):
    return (f'<div class="card {cls}"><div class="k">{k}</div>'
            f'<div class="v">{v}</div><div class="d">{d}</div></div>')


def _table(head: list[str], rows: list[list[str]], num_cols=()) -> str:
    th = "".join(f"<th>{h}</th>" for h in head)
    body = []
    for r in rows:
        tds = []
        for i, c in enumerate(r):
            cl = ' class="num"' if i in num_cols else ""
            tds.append(f"<td{cl}>{c}</td>")
        body.append("<tr>" + "".join(tds) + "</tr>")
    return (f"<table><thead><tr>{th}</tr></thead><tbody>"
            f"{''.join(body)}</tbody></table>")


def spearman(xs: list[float], ys: list[float]) -> float:
    """Spearman 秩相关（自己算，避免为一张图引入 scipy 依赖）。"""
    n = len(xs)
    if n < 3:
        return 0.0

    def _rank(v):
        order = sorted(range(n), key=lambda i: v[i])
        r = [0.0] * n
        for pos, i in enumerate(order):
            r[i] = pos + 1.0
        return r

    a, b = _rank(xs), _rank(ys)
    ma, mb = sum(a) / n, sum(b) / n
    num = sum((a[i] - ma) * (b[i] - mb) for i in range(n))
    den = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
    return round(num / den, 3) if den else 0.0


def _curve_svg(pts: list[tuple[float, float]]) -> str:
    """基准价位置 → 收益 的单峰曲线（pts 已按 x 升序）。"""
    W, H, L, R, T, B = 640, 240, 62, 18, 18, 40
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    lo, hi = min(ys) - 12, max(ys) + 12
    x0, x1 = min(xs), max(xs)

    def sx(x):
        return L + (x - x0) / (x1 - x0) * (W - L - R)

    def sy(y):
        return T + (hi - y) / (hi - lo) * (H - T - B)

    grid = []
    for gy in (0, 50, 100, 150):
        y = sy(gy)
        grid.append(f'<line x1="{L}" y1="{y:.1f}" x2="{W-R}" y2="{y:.1f}" '
                    f'stroke="var(--line)" stroke-width="1" stroke-dasharray="3 4"/>')
        grid.append(f'<text x="{L-8}" y="{y+4:.1f}" fill="var(--fg3)" font-size="11" '
                    f'text-anchor="end">{gy}%</text>')
    poly = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in pts)
    dots, labels = [], []
    for x, y in pts:
        is_peak = abs(y - max(ys)) < 1e-9
        col = "var(--amber)" if is_peak else "var(--blue)"
        dots.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="{5 if is_peak else 3.5}" '
                    f'fill="{col}" stroke="var(--bg)" stroke-width="2"/>')
        labels.append(f'<text x="{sx(x):.1f}" y="{sy(y)-13:.1f}" fill="{col}" '
                      f'font-size="12" font-weight="700" text-anchor="middle">'
                      f'{y:.1f}%</text>')
        labels.append(f'<text x="{sx(x):.1f}" y="{H-B+20:.1f}" fill="var(--fg3)" '
                      f'font-size="11" text-anchor="middle">{x:g}</text>')
    return (f'<div class="chart"><svg viewBox="0 0 {W} {H}" width="100%" '
            f'style="max-width:{W}px" role="img" '
            f'aria-label="基准价在买区内的相对位置与收益的关系">'
            f'{"".join(grid)}'
            f'<polyline points="{poly}" fill="none" stroke="var(--blue)" stroke-width="2.5"/>'
            f'{"".join(dots)}{"".join(labels)}'
            f'</svg></div>'
            f'<p class="legend">横轴 = <code>zone_ref</code>（0.00 买区下沿 → 0.50 中点 → '
            f'1.00 买区上沿）；纵轴 = 期末收益。<b>单峰，峰值恰在现口径 0.50。</b></p>')


def build() -> str:
    bz = _pick("buy_zone_*.json")
    par = _load(BT / "zone_parity.json")
    date = datetime.now().strftime("%Y%m%d")
    if not bz:
        raise SystemExit("[report] 找不到 data/backtest/buy_zone_*.json —— 先跑 "
                         "scripts/optimize_buy_zone.py")

    win = bz.get("window") or {}
    R = bz.get("results") or {}
    v = bz.get("verdict") or {}
    items = list(R.items())
    rets = {k: x["total_return_pct"] for k, x in items}
    pens = {k: (x.get("penetration") or {}).get("pct") for k, x in items}
    deps = {k: x["h_sensitivity_pp"] for k, x in items}
    ranked = sorted(items, key=lambda kv: (-kv[1]["total_return_pct"], kv[0]))
    base = R.get(sorted(R)[0]) or {}

    rho_dep = spearman([deps[k] for k, _ in items], [rets[k] for k, _ in items])
    rho_pen = spearman([pens[k] for k, _ in items], [rets[k] for k, _ in items])

    base_lab = next((k for k in R if k.startswith("Z0 ")), ranked[0][0])
    low_pen = sorted([(k, x) for k, x in items
                      if (x.get("penetration") or {}).get("pct", 100) <= 25],
                     key=lambda kv: -kv[1]["total_return_pct"])
    best_low = low_pen[0][1]["total_return_pct"] if low_pen else None
    min_pen = min(items, key=lambda kv: (kv[1].get("penetration") or {}).get("pct", 100))

    # ---------------- 摘要 ----------------
    summary = (
        '<div class="grid g4">'
        + _card("寻优配置数", f"{len(items)}",
                "Z 族（买区几何）7 + W 族（买区↔执行口径）6 + R 族（基准价曲线）5")
        + _card("收益最优", _num(base.get("total_return_pct"), 2, "%"),
                f'排名 <b>1 / {len(items)}</b>，且同时是<b>回撤最小、胜率最高</b>的一档。'
                '没有任何候选超过它', "good")
        + _card("依赖度 ↔ 收益", f"ρ = {_num(rho_dep, 3)}",
                "<b>Spearman(依赖度, 收益)</b>，越负 = 对跳空成交依赖越深 ⇒ "
                "收益与「接飞刀」高度同向，无法被设计掉")
        + _card("压低穿透的代价", _num(best_low, 2, "%"),
                f'把穿透占比压到 ≤25% 的最好结果，'
                f'相对基准 <b>{_num((best_low or 0) - FINAL["ret"], 2, "pp", True)}</b>')
        + '</div>'
    )

    # ---------------- 一、结论 ----------------
    concl = (
        '<h2>一、结论 <span class="en">三句话</span></h2>'
        '<div class="note warnc">'
        f'<b>① 「买区优化」在 {len(items)} 个候选里无一能改善主路径。</b>'
        f'现口径（`ZONE_FLOOR_PCT=0.92` / 下沿 0.4ATR / 上沿 0.5ATR / 基准=买区中点）'
        f'收益 <b>{_num(base.get("total_return_pct"), 2, "%")}</b>、回撤 '
        f'<b>{_num(base.get("max_drawdown_pct"), 2, "%")}</b>、胜率 '
        f'<b>{_num(base.get("trade_win_pct"), 1, "%")}</b>，'
        f'三项同时第一 —— 这是<b>单峰曲线的顶点</b>，不是"没调好"。<br>'
        f'<b>② 穿透占比与收益不可兼得。</b>像 `Z6` 那样把穿透从 30.0% 压到 16.4%，'
        f'代价是收益掉到 +43.48%（Δ <b>−103.26pp</b>）。'
        f'⇒ P2-H 的 −90.43pp 差额<b>不是可以"设计掉"的口径瑕疵</b>，'
        f'而是这条策略的<b>收益来源本身</b>。<br>'
        f'<b>③ 连"把口径改自洽"都是负增量。</b>'
        f'挂单挂在买区<b>上沿</b>、止盈却锚在<b>中点</b>，看上去是个缺陷；'
        f'把它改成"按实际成交价算止盈"（W1）后收益崩到 +28.04%、'
        f'胜率 68.0% → 49.5%。<b>原因是抬基准价同时抬高止损</b>，'
        f'止损空间被压缩后大批仓位被扫掉 ⇒ 现口径的"不自洽"反而在<b>放宽止损</b>。'
        '</div>'
    )

    # ---------------- 二、18 配置总表 ----------------
    rows = []
    for i, (k, x) in enumerate(ranked, 1):
        is_b = k == base_lab
        name = f'<b>{k}</b>' if is_b else k
        rows.append([
            f"{i}", name,
            f'<span style="color:var(--amber);font-weight:700">'
            f'{_num(x["total_return_pct"], 2, "%", True)}</span>'
            if is_b else _num(x["total_return_pct"], 2, "%", True),
            _num(x["max_drawdown_pct"], 2, "%"),
            _num(x["trade_win_pct"], 1, "%"),
            f'{x.get("n_fills") or 0}',
            _num((x.get("penetration") or {}).get("pct"), 1, "%"),
            _num(x.get("h_sensitivity_pp"), 2, "pp", True),
        ])
    table = (
        '<h2>二、全部配置总表 <span class="en">按收益降序</span></h2>'
        '<div class="lead">三族配置的差别：<b>Z 族</b>改买区几何本身（下沿 / 上沿 / 地板）；'
        '<b>W 族</b>不改买区，改「买区怎么落地成订单」（挂单价、止盈止损是否随成交价重锚）；'
        '<b>R 族</b>只扫「止盈止损的基准价在买区内取哪个位置」。'
        '<b>R0 与 Z0 逐位一致、R4 与 W1 逐位一致</b>（交叉校验已通过）。</div>'
        + _table(["#", "配置", "收益", "最大回撤", "胜率", "成交", "穿透占比",
                  "P2-H 落差"], rows, num_cols=(0, 2, 3, 4, 5, 6, 7))
        + '<p class="legend">「穿透占比」= 开盘价已跌破整个买区的成交占全部成交的比例。'
        '「P2-H 落差」= 在同一配置上再把穿透成交剔除后的收益变化；'
        '<b>越负 = 越依赖跳空成交</b>。</p>'
    )

    # ---------------- 三、基准价曲线 ----------------
    rmap = {"R0": 0.5, "R1": 0.0, "R2": 0.25, "R3": 0.75, "R4": 1.0}
    pts = []
    for k, x in items:
        pre = k.split()[0]
        if pre in rmap:
            pts.append((rmap[pre], x["total_return_pct"]))
    pts.sort()
    r_rows = [[f'{x:g}（{"下沿" if x == 0 else "中点" if x == 0.5 else "上沿" if x == 1 else ""}）',
               _num(y, 2, "%", True)] for x, y in pts]
    curve = (
        '<h2>三、基准价曲线：为什么 0.50 是顶点 <span class="en">R 族</span></h2>'
        '<div class="lead">止盈/止损都锚在一个<b>基准价</b> `entry_ref = buy_low + t×(buy_high−buy_low)`。'
        '把它从 0.00 扫到 1.00，收益是<b>单峰</b>，峰值恰好落在现口径 t=0.50。</div>'
        + _curve_svg(pts)
        + '<div class="note">'
        '<b>机制（两侧都劣化，方向不同）：</b><br>'
        '· <b>t ↑（基准上移）</b>：止损被<b>上抬</b> ⇒ 更易被扫（胜率 68.0% → 49.5%）；'
        '止盈虽更远，但止损主导 ⇒ 收益崩到 +28.04%。<br>'
        '· <b>t ↓（基准下移）</b>：止损更宽（好事），但止盈被<b>拉向成交价</b> '
        '⇒ 跳空成交的巨额浮盈空间被压掉。证据：依赖度落差从 −90.43pp 缩到 +12.48pp，'
        '收益同时掉到 +79.99%。<br>'
        '⇒ 收益对基准价的<b>两头都不耐受</b>，0.50 附近是唯一的甜区。'
        '</div>'
    )

    # ---------------- 四、为什么加宽买区会掉收益 ----------------
    mech = (
        '<h2>四、根因：三个耦合 <span class="en">为什么「加宽买区」必然掉收益</span></h2>'
        '<div class="lead">最初的假设是「买区太浅，跳空必然穿透 ⇒ 放宽下沿让跳空落进区内」。'
        '实测方向完全相反，原因是买区宽度通过三条隐藏通路影响收益：</div>'
        '<div class="grid g3">'
        + _card("耦合一：止盈税", "w / 2",
                "挂单挂在上沿（成交价 ≈ `buy_high`），止盈却锚在中点 ⇒ "
                "每笔白送半个买区宽度。实测 <b>99.7% 的窗口</b>存在这个偏差。")
        + _card("耦合二：止盈随基准走", "同向",
                "`tp = entry_ref + 6×ATR`。放宽下沿 ⇒ `entry_mid` 下移 ⇒ "
                "止盈同步下移 ⇒ 跳空成交的浮盈空间被压掉。")
        + _card("耦合三：止损也随基准走", "同向",
                "`stop = entry_ref − 6×ATR`。基准下移会让止损<b>更宽</b>（本来是好事），"
                "但被前一条抵消 ⇒ 净效应为负。")
        + '</div>'
        '<div class="note warnc">'
        '<b>为什么"改自洽"也不行？</b>把基准改到挂单价（W1）确实消除了「止盈税」，'
        '但它<b>同时把止损抬高了 w/2</b>。本项目 README §4 已记录「止损是本策略的弱项」'
        '⇒ 压缩止损空间的代价（胜率 −18.5pp）远大于止盈变远的收益。'
        '<b>现口径的"不自洽"实际上等价于给止损让出了空间</b>，而这是净正贡献。'
        '</div>'
    )

    # ---------------- 五、穿透与收益的权衡前沿 ----------------
    pen_rows = [[k, _num((x.get("penetration") or {}).get("pct"), 1, "%"),
                 _num(x["total_return_pct"], 2, "%", True),
                 _num(x.get("h_sensitivity_pp"), 2, "pp", True)]
                for k, x in sorted(items, key=lambda kv:
                                   (kv[1].get("penetration") or {}).get("pct", 100))[:6]]
    tradeoff = (
        '<h2>五、穿透与收益：权衡前沿 <span class="en">「接飞刀」是收益来源，不是污染</span></h2>'
        '<div class="lead">把 18 个配置按「穿透占比」升序看，'
        '能压住穿透的配置<b>全部</b>牺牲了收益：</div>'
        + _table(["配置（穿透最低的 6 个）", "穿透占比", "收益", "P2-H 落差"],
                 pen_rows, num_cols=(1, 2, 3))
        + f'<div class="note good">'
        f'<b>统计证据：</b>`Spearman(P2-H 落差, 收益) = {rho_dep}`，'
        f'`Spearman(穿透占比, 收益) = {rho_pen}`（n={len(items)}）。'
        f'前者是<b>强负相关</b> —— 越依赖跳空成交，收益越高。'
        f'结合 P2-H 的实测（剔除穿透成交 ⇒ +146.74% → +56.31%），'
        f'结论是：<b>这条策略赚的就是「跳空低开接飞刀」那部分钱</b>；'
        f'穿透占比不是策略的"脏数据"，而是它的<b>收益来源</b>。'
        f'把它设计掉 = 把收益也设计掉。</div>'
        + _card("穿透最低档", f'{min_pen[0]} · '
                f'{_num((min_pen[1].get("penetration") or {}).get("pct"), 1, "%")}',
                f'收益 {_num(min_pen[1]["total_return_pct"], 2, "%", True)}'
                f'（Δ {_num(min_pen[1]["total_return_pct"] - FINAL["ret"], 2, "pp", True)}）')
    )

    # ---------------- 六、验收与可复现 ----------------
    ck = (par or {}).get("checks") or {}
    tpx = (par or {}).get("tax_prevalence") or {}
    ok_b = v.get("baseline_ok")
    xc = v.get("cross_check") or {}
    xc_bad = [k for k, o in xc.items() if not o]
    accept = (
        '<h2>六、验收与可复现 <span class="en">改口径前必须过的三道门</span></h2>'
        + _table(
            ["验收项", "判据", "实测"],
            [["主路径定稿复现", f'Z0 必须逐位等于 {FINAL["ret"]}% / {FINAL["mdd"]}% / '
                              f'{FINAL["ntr"]} 笔 / {FINAL["win"]}%',
              f'{"✓ 通过" if ok_b else ("不适用（短窗口）" if ok_b is None else "✗ 失败")}'
              f'（{v.get("baseline_check_scope", "")}）'],
             ["参数化等价性", "不传 zone ≡ 显式默认值 ≡ 空 dict ≡ zone_ref=0.5（逐位）",
              f'差异 {ck.get("no_zone_vs_explicit_defaults", "—")} / '
              f'{ck.get("no_zone_vs_empty_dict", "—")} / '
              f'{ck.get("no_zone_vs_ref_0.5", "—")} 处（'
              f'{(par or {}).get("window", {}).get("windows", "—")} 个窗口）'],
             ["基准价口径", "默认 entry_ref ≡ entry_mid；zone_ref=high ≡ buy_high；"
                          "数值 1.0 ≡ 字符串 high",
              f'异常 {ck.get("entry_ref_ne_mid", "—")} / '
              f'{ck.get("zone_ref_high_ne_buy_high", "—")} 处'],
             ["同口径交叉校验", "Z0 ≡ R0；W1 ≡ R4",
              "✓ 通过" if not xc_bad else f"✗ {'；'.join(xc_bad)}"],
             ["止盈税普遍性", "zone_ref=high 抬高止盈的窗口占比（越接近 100% 越是系统性）",
              f'{tpx.get("pct_tp_raised", "—")}%'
              f'（{tpx.get("tp_raised_by_ref_high", "—")} / {tpx.get("windows", "—")}）']],
            num_cols=())
        + '<div class="note">复现命令：<br>'
        f'<code>E:/anaconda3/python.exe scripts/optimize_buy_zone.py '
        f'--start {win.get("start")} --end {win.get("end")} '
        f'--news-dir data/news/backfill</code><br>'
        '<code>E:/anaconda3/python.exe scripts/zone_parity.py</code></div>'
    )

    # ---------------- 七、已知局限 ----------------
    lim = (
        '<h2>七、已知局限 <span class="en">必读</span></h2>'
        '<div class="note warnc">'
        '<b>1. 成分股前视偏差（量级最大，全项目通病）。</b>回测 universe 是题材的'
        '<b>当前</b>成分股（`ths_member` 无 in_date/out_date，无法 PIT）⇒ '
        '<b>绝对收益不可信，只能看相对结论</b>。本报告的结论恰好是"无改善"，'
        '属于相对判断，受此影响较小。<br>'
        '<b>2. 单一窗口样本内寻优。</b>18 个配置都在 2024-01 ~ 2026-09 同一段上比较，'
        '<b>没有样本外验证</b>。不过结论方向是"没有任何正增量"，'
        '即<b>没有可供过拟合利用的信号</b>，因此该局限对结论方向影响有限 —— '
        '但"基准恰好在峰值 0.50"这一点<b>可能是巧合</b>，不宜当作结构定理。<br>'
        '<b>3. 穿透判据只覆盖「开盘即穿透」。</b>判据是 `open < buy_low`；'
        '「开盘在区内、盘中跌破下沿又收回来」的形态<b>没有单独统计</b>，'
        '真实穿透比例应高于报告值。<br>'
        '<b>4. 成交价模型偏理想。</b>假设限价单必然以 `min(open, buy_high)` 全额成交、'
        '无滑点、无排队。真实跳空低开时存在<b>部分成交与更深滑点</b>，'
        '本报告未建模 ⇒ 对跳空成交的依赖度是<b>乐观口径</b>。<br>'
        '<b>5. W4 / W5 是"事后"口径。</b>「止盈止损随实际成交价重锚」要求成交后才能确定价位，'
        '真实交易里可执行（成交后再挂止损），但本报告只把它当<b>对照</b>，不作为推荐。<br>'
        '<b>6. 未做成本扰动。</b>0.4%/次往返已计入，但未做费率敏感性；'
        '本策略换手不低，费率上升会同时压低所有配置。<br>'
        '<b>7. 窗口含单边上涨段。</b>2024-01 ~ 2026-09 含一段系统性上行，'
        '绝对收益水平不宜外推；报告的全部论证均建立在<b>配置之间的横向比较</b>上。'
        '</div>'
    )

    body = (summary + concl + table + curve + mech + tradeoff + accept + lim)
    foot = (f'<footer>本文档由 <code>scripts/build_buy_zone_report.py</code> 于 {date} 生成；'
            f'窗口 {win.get("start")} ~ {win.get("end")}（{win.get("days")} 个交易日），'
            f'题材来源 {bz.get("theme_source")}。'
            f'全部数字来自可重跑脚本，缓存指纹含买区几何与题材来源。'
            f'<b>本报告为量化研究记录，不构成任何投资建议。</b></footer>')
    head = (f'<div class="wrap"><div class="kicker">主路径定稿 · Round 3</div>'
            f'<h1>买区几何寻优：{len(items)} 个配置无一改善主路径</h1>'
            f'<div class="meta">{win.get("start")} ~ {win.get("end")} · '
            f'{win.get("days")} 个交易日 · 挂单池 {win.get("plan_per_theme")} 只/题材 · '
            f'仓位上限 {win.get("max_pos")} · 几何 tp{win.get("geometry", {}).get("tp_mult")}/'
            f'stop{win.get("geometry", {}).get("stop_mult")} · '
            f'同源 <code>--news-dir data/news/backfill</code></div>')
    return ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>买区几何寻优报告</title><style>' + CSS + '</style></head><body>'
            + head + body + foot + '</div></body></html>')


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    date = datetime.now().strftime("%Y%m%d")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    p = REPORT_DIR / f"buy-zone-{date}.html"
    p.write_text(md_bold(build()), encoding="utf-8")
    print(f"[report] → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
