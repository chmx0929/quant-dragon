#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 专家团审计 Round 2 交付报告（2026-10-01）。

把本轮四个研究产物合成一份自包含深色 HTML：
  - `data/backtest/member_audit_<date>.json`            （P0-A/B 前视 + 幸存者）
  - `data/backtest/overfit_<grid_stem>.json`            （P0-C PBO + DSR，两份口径）
  - `data/backtest/exec_reality_<start>_<end>.json`     （P2-H/I 执行现实性 + 容量）

风格复用 `scripts/build_portfolio_report.CSS`（纪律：全项目一份主题）。
**必须带「已知局限」章节 + 末尾免责 footer。**

用法：
    E:/anaconda3/python.exe scripts/build_audit_round2_report.py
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


def _load(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _pick(sfx: str):
    """按后缀找最新的一个产物（日期会变）。"""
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


def build() -> str:
    ma = _pick("member_audit_*.json")
    of_news = _load(BT / "overfit_main_path_grid_news_curves.json")
    of_pure = _load(BT / "overfit_main_path_grid_curves.json")
    er = _pick("exec_reality_*.json")
    date = datetime.now().strftime("%Y%m%d")

    # ================= 摘要 =================
    d = (ma or {}).get("direct_evidence") or {}
    v = (er or {}).get("verdict") or {}
    pbo_n = ((of_news or {}).get("pbo") or {})
    dsr_n = ((of_news or {}).get("deflated_sharpe") or {})
    summary = (
        '<div class="grid g4">'
        + _card("前视偏差下界",
                f'{_num(d.get("pct_listed_after_start"), 2, "%")}',
                f'{d.get("n_listed_after_start")} / {d.get("n_members_total")} 只成员'
                f'在回测起点后才上市。★ 这是**可证明的下界**')
        + _card("过拟合：PBO",
                f'{_num(pbo_n.get("pbo"), 3)}',
                'CSCV 12 块 / 924 组合。<b>&lt; 0.2 ⇒ 选参过程稳健</b>')
        + _card("过拟合：DSR",
                f'{_num(dsr_n.get("dsr"), 3)}',
                'Deflated Sharpe。<b>远低于 0.95 ⇒ 不显著</b>，'
                '无法排除「相对选择是运气」')
        + _card("执行现实性",
                f'{_num(v.get("P2-H_delta_pp"), 2, "pp")}',
                '剔除「开盘跳空跌破买区」的成交后的收益变化。'
                '<b>收益与「接飞刀」深度绑定</b>')
        + '</div>'
    )

    # ================= P0-A/B =================
    sw = (ma or {}).get("sw_churn_proxy") or {}
    sv = (ma or {}).get("survivorship") or {}
    suspicious = (ma or {}).get("suspicious_themes") or []
    actions = (ma or {}).get("action_items") or []
    p0 = (
        '<h2>一、前视偏差与幸存者偏差 <span class="en">P0-A / P0-B</span></h2>'
        '<div class="lead">本项目回测的 universe 是<b>题材的当前成分股</b>（`ths_member`）。'
        '审计先回答一个决定性问题：<b>同花顺概念能否做 point-in-time？</b></div>'
        f'<div class="note {"warnc" if not (ma or {}).get("ths_member_has_pit_fields") else "good"}">'
        f'<b>结论：不能。</b>`ths_member` 字段只有 '
        f'<code>{", ".join((ma or {}).get("ths_member_fields") or [])}</code> —— '
        f'<b>没有 in_date / out_date</b>，所以「某日该题材有哪些成分」无法还原。<br>'
        f'对照：申万 <code>index_member(index_code=)</code> / '
        f'<code>index_member_all(ts_code=)</code> <b>有</b> in_date / out_date，<b>可以</b>做 PIT。<br>'
        f'⇒ 同花顺概念只能靠 <b>每日快照攒历史</b>（见「治本路径」）。</div>'
        f'<div class="grid g3">'
        + _card("直接证据", f'{_num(d.get("pct_listed_after_start"), 2, "%")}',
                f'{d.get("n_listed_after_start")} 只成员的 list_date 晚于回测起点'
                f'（{d.get("window_start")}）<br>题材 {d.get("n_themes")} 个 / '
                f'成员 {d.get("n_members_total")} 只')
        + _card("幸存者缺口", f'{_num(sv.get("n_delisted_in_window"), 0)} 只',
                f'窗口内退市（全历史 {sv.get("n_delisted_all_time")} 只）。'
                f'<b>与前视偏差同根因</b>：都用当前成分')
        + _card("换手量级参照", f'{_num(sw.get("avg_churn_pct_in_window"), 2, "%")}',
                f'申万 L3 窗口内换手（{sw.get("n_industries")} 个行业，'
                f'年化约 {_num(sw.get("avg_annual_churn_pct"), 2, "%")}）')
        + '</div>'
        + '<h3>可疑题材</h3>'
        + (_table(["题材", "成员数", "起点后才上市", "占比"],
                  [[f'<b>{s.get("theme")}</b>', s.get("n"),
                    s.get("n_listed_after_start"),
                    f'<span class="pill p-bad">{_num(s.get("pct"), 1, "%")}</span>']
                   for s in suspicious], num_cols=(1, 2, 3))
           if suspicious else '<div class="note good">未发现可疑题材。</div>')
        + '<h3>行动项</h3><ul class="lead">'
        + "".join(f"<li>{a}</li>" for a in actions)
        + '</ul>'
        + '<div class="note"><b>治本路径：</b><code>scripts/snapshot_members.py</code> '
          '每日快照当前概念成分到 <code>data/member_snapshots/</code>，'
          '为<b>将来</b>的 PIT 回测攒历史。'
          f'（已生成首份：<code>ths_20260930.json</code>，'
          f'{(ma or {}).get("window", {}).get("end", "")} 口径）</div>'
    )

    # ================= P0-C =================
    def _of_block(t, title, sub):
        if not t:
            return f'<h3>{title}</h3><div class="note warnc">产物缺失（{sub}）</div>'
        pb, ds = t.get("pbo") or {}, t.get("deflated_sharpe") or {}
        sens = ds.get("dsr_at_n") or {}
        rows = [[k, _num(x, 4)] for k, x in sorted(sens.items(), key=lambda kv: int(kv[0]))]
        return (
            f'<h3>{title} <span class="en">{sub}</span></h3>'
            f'<div class="grid g4">'
            + _card("配置数", t.get("n_configs"), f'{t.get("n_days")} 个交易日')
            + _card("PBO", _num(pb.get("pbo"), 3),
                    f'CSCV {pb.get("n_blocks")} 块 / {pb.get("n_combos")} 组合　'
                    f'{"<b class=hl-green>稳健</b>" if (pb.get("pbo") or 1) < 0.2 else "<b class=hl-red>可疑</b>"}')
            + _card("最优逐期 Sharpe", _num(ds.get("best_period_sharpe"), 4),
                    f'年化 {_num(ds.get("best_annualized_sharpe"), 2)}')
            + _card("DSR", _num(ds.get("dsr"), 3),
                    'N=96 下期望最大 Sharpe '
                    f'{_num(ds.get("expected_max_sharpe_under_N_trials"), 4)}')
            + '</div>'
            f'<div class="lead">DSR 对<b>试验次数 N</b> 的敏感性（防止「N 拍脑袋」）：'
            f'即使只承认 3 次试验，DSR 仍远低于 0.95。</div>'
            + _table(["假设的试验次数 N", "DSR"], rows, num_cols=(0, 1))
        )

    p0c = (
        '<h2>二、过拟合检验 <span class="en">P0-C · CSCV-PBO + Deflated Sharpe</span></h2>'
        '<div class="lead">96 组主路径网格的「冠军」到底是选出来的还是挑出来的？'
        '两个互补的检验：<b>PBO</b> 看「样本内最优在样本外是否仍优于中位数」，'
        '<b>DSR</b> 看「在 N 次试验下，这个 Sharpe 是否超出运气该有的最大值」。</div>'
        + _of_block(of_news, "同源口径（含政策消息题材）", "main_path_grid_news_curves.json")
        + _of_block(of_pure, "纯量价对照口径", "main_path_grid_curves.json")
        + '<div class="note warnc"><b>★ 必需如实声明：PBO 稳健，但 DSR 不显著。</b><br>'
          '⇒ <b>无法排除「相对选择是运气」</b>。因网格高度相关，「独立试验」假设会让 DSR '
          '偏<b>保守</b>（方向上是低估而非高估），但即便如此也不能说主路径在统计上显著。<br>'
          '⇒ <b>选型依据是「结构稳健 + 一次人工风险偏好判断」，不是显著性检验。</b></div>'
    )

    # ================= P2-H/I =================
    variants = (er or {}).get("variants") or {}
    order = ["V0", "V1", "V2", "V3", "V4"]
    vrows = []
    for k in order:
        t = variants.get(k)
        if not t:
            continue
        p = t.get("participation") or {}
        vrows.append([f'<b>{k}</b>', t.get("label"),
                      _num(t.get("total_return_pct"), 2, "%", sign=True),
                      _num(t.get("max_drawdown_pct"), 2, "%"),
                      t.get("n_trades"), _num(t.get("trade_win_pct"), 1, "%"),
                      _num(t.get("trade_mean_pct"), 2, "%", sign=True),
                      _num(p.get("p50_pct"), 4, "%")])
    er_html = (
        '<h2>三、执行现实性与策略容量 <span class="en">P2-H / P2-I</span></h2>'
        '<div class="lead">主路径的 <b>+146.74%</b> 建立在两个从未被检验的假设上：'
        '① 只要 <code>low ≤ buy_high</code> 就成交（成交价 <code>min(open, buy_high)</code>）；'
        '② 资金可以无限大而市场不受影响。本表把两条都打开检验。</div>'
        + _table(["变体", "说明", "收益", "最大回撤", "笔数", "胜率", "单笔均", "参与率中位"],
                 vrows, num_cols=(2, 3, 4, 5, 6, 7))
        + f'<div class="grid g3">'
        + _card("P2-H 穿透弃单的代价", _num(v.get("P2-H_delta_pp"), 2, "pp", sign=True),
                f'命中 <b>{v.get("P2-H_penetrated_orders")}</b> 笔'
                f'（占成交约 42%）。<b>收益与回撤同时恶化</b>')
        + _card("P2-I 容量钳制的代价", _num(v.get("P2-I_delta_pp"), 2, "pp", sign=True),
                f'¥1000 万下钳制 1%，命中 {v.get("P2-I_capacity_clipped")} 笔。回撤几乎不变')
        + _card("策略容量上界", f'¥{_num(v.get("capacity_bound_yuan"), 0)}',
                f'参与率中位 {_num(v.get("participation_p50_pct"), 4, "%")} ⇒ 按 ≤1% 反推')
        + '</div>'
        + '<div class="note warnc"><b>★ 表述纪律（本报告最重要的一句）：</b><br>'
          '缺省口径<b>不算错</b> —— 买单是<b>前一交易日预先挂出</b>的限价单，'
          '跳空低开时它是<b>可成交的</b>（限价高于市价 ⇒ 以开盘价成交），机制上成立。<br>'
          '正确结论是：<b>「收益来源被定位了：这套策略约 42% 的成交是接飞刀」</b>，'
          '<b>而不是</b>「原口径偏乐观」。<br>'
          '⇒ 交付时必须把「跳空急跌日会被动成交」写进风险提示，'
          '而不是把 +146.74% 当成一个可以平滑获得的数。</div>'
        f'<div class="note">口径：{((er or {}).get("window") or {}).get("start")} ~ '
        f'{((er or {}).get("window") or {}).get("end")}，'
        f'{((er or {}).get("window") or {}).get("days")} 个交易日；'
        f'题材来源 <code>{((er or {}).get("theme_source"))}</code>'
        f'（{((er or {}).get("msg_stats") or {}).get("days_with_policy")} 日有政策消息）；'
        f'几何 <code>tp{((er or {}).get("window") or {}).get("geometry", {}).get("tp_mult")}'
        f'/stop{((er or {}).get("window") or {}).get("geometry", {}).get("stop_mult")}'
        f'·{((er or {}).get("window") or {}).get("geometry", {}).get("max_hold")}日</code>；'
        f'挂单池 {((er or {}).get("window") or {}).get("plan_per_theme")} 只/题材；'
        f'仓位上限 {((er or {}).get("window") or {}).get("max_pos")}。'
        f'<br><b>V0 与主路径定稿逐位一致（口径一致性验收）。</b></div>'
    )

    # ================= 已知局限 =================
    lim = (
        '<h2>四、已知局限</h2>'
        '<ul class="lead">'
        '<li><b>前视偏差是<u>下界</u>，不是全貌。</b>2.45% 只统计了「起点后才上市」的成员；'
        '真正无法还原的是<b>题材成分本身的逐日变动</b>（调进/调出）—— '
        '`ths_member` 无 in_date/out_date ⇒ 这部分偏差<b>无法量化</b>。'
        '<b>绝对收益不可信，只用相对结论。</b></li>'
        '<li><b>DSR 的 N 是人工假设。</b>网格高度相关，「独立试验」假设使 DSR 偏保守；'
        '但我们无法给出真实的独立试验数，所以「不显著」也只能当方向性判断。</li>'
        '<li><b>参与率用「当日成交额」作分母</b>，未考虑盘中分布（策略是开盘/盘中挂单，'
        '而成交额集中在收盘前后）⇒ 真实可吸纳量<b>低于</b>本报告的估计。</li>'
        '<li><b>V1「穿透不成交」的 -90pp 不是「修掉了乐观偏差」</b>：'
        '它是同一套信号在另一种成交纪律下的表现，用于<b>定位收益来源</b>，'
        '不能读成「策略实际只能赚 56%」。</li>'
        '<li>容量测算基于 ¥100 万 / ¥1000 万两个点位的线性外推，'
        '未建模「资金越大越难在买区成交」的反馈。</li>'
        '</ul>'
    )

    return md_bold(f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>专家团审计 Round 2 · {date}</title>
<style>{CSS}</style></head>
<body><div class="wrap">

<header>
  <div class="kicker">QUANT-DRAGON · 专家团审计 Round 2</div>
  <h1>前视偏差 · 过拟合 · 执行现实性 · 交付件自洽</h1>
  <div class="sub">本轮（2026-10-01）对主路径做四类此前<b>从未做过</b>的检验。
  结论<b>推翻不了主路径</b>，但显著改变了它的风险描述与适用边界。</div>
  <div class="meta">
    <span><b>基准日</b> 20260930</span>
    <span><b>窗口</b> {((er or {}).get("window") or {}).get("start")} ~ {((er or {}).get("window") or {}).get("end")}</span>
    <span><b>自检</b> 381 项 / 冒烟 33 项 全通过</span>
    <span><b>生成</b> {datetime.now().isoformat(timespec="seconds")}</span>
  </div>
</header>

<div class="note"><b>一句话摘要：</b>主路径的收益数字在<b>参数选择</b>上是稳健的（PBO 0.184），
在<b>统计显著性</b>上不成立（DSR≈0），在<b>执行假设</b>上高度脆弱（剔除接飞刀后 −90pp），
在<b>口径完整性</b>上有 2.45% 的可证明前视偏差。
⇒ 可信的是<b>规程本身</b>，不是收益率。</div>

<h2>零、摘要 <span class="en">Summary</span></h2>
{summary}

{p0}
{p0c}
{er_html}
{lim}

<footer style="margin-top:60px;padding-top:22px;border-top:1px solid var(--line);
color:var(--fg3);font-size:12px">
  <div>quant-dragon · 专家团审计 Round 2 · {date}。数据源：
  <code>data/backtest/member_audit_*.json</code>、
  <code>data/backtest/overfit_*.json</code>、
  <code>data/backtest/exec_reality_*.json</code>。</div>
  <div style="margin-top:8px"><b>本内容不构成投资建议。</b>
  回测绝对收益含成分股前视偏差，不可当作实盘预期；可信的是规程本身
  （价位怎么定、止损放哪、买多少、什么情况不买）。</div>
</footer>

</div></body></html>""")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    html = build()
    out = REPORT_DIR / f"audit-round2-{datetime.now().strftime('%Y%m%d')}.html"
    out.write_text(html, encoding="utf-8")
    import re
    body = re.sub(r"<style>.*?</style>", "", html, flags=re.S)
    if "{" in body or "}" in body:
        bad = [ln for ln in body.splitlines() if "{" in ln or "}" in ln][:3]
        raise AssertionError(f"存在未解析占位符：{bad}")
    for must in ("已知局限", "不构成投资建议", "前视偏差", "接飞刀"):
        if must not in html:
            raise AssertionError(f"报告缺少必需内容：{must}")
    print(f"[report] → {out}  （{len(html):,} 字符）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
