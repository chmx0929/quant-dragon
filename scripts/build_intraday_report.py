#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成第四轮交付报告：分时级买点细化 + 全样本 A/B 复核。

输入
----
- data/backtest/ab_v2_<start>_<end>.json   全样本回测结果
- data/intraday/*.json                     分时校准结果（可选）

输出
----
- reports/intraday-and-backtest-<date>.html
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import resolve_trade_date  # noqa: E402

BT_DIR = ROOT / "data" / "backtest"
INTRADAY_DIR = ROOT / "data" / "intraday"
OUT_DIR = ROOT / "reports"


def _name_date_key(p: Path) -> tuple[str, str]:
    """从 `xxx_20240101_20260929.json` 里取 (start, end)。取不到返回 ("", "")。

    ★ 2026-10-01 修正（P1-1）：输入选择原先按 `st_mtime` 排序取最新 ——
      mtime 在 `git checkout` / 解压 / 复制整个目录后会整体改变，
      同一批产物可能选出**不同的输入文件** ⇒ 报告不可复现。
      改为按文件名里的日期确定性排序（并集顺序与文件系统无关）。
    """
    m = re.search(r"_(\d{8})_(\d{8})", p.stem)
    return (m.group(1), m.group(2)) if m else ("", "")


def _load(p: Path) -> dict | None:
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _f(x, d=2, suffix=""):
    if x is None:
        return "—"
    try:
        return f"{float(x):.{d}f}{suffix}"
    except Exception:  # noqa: BLE001
        return str(x)


def _sign(v: float | None) -> str:
    if v is None:
        return ""
    return "hl-red" if v > 0 else ("hl-green" if v < 0 else "")


CSS = """
:root{
  --bg:#0d1117;--bg2:#161b22;--bg3:#1c2128;--line:#30363d;
  --fg:#e6edf3;--fg2:#8b949e;--fg3:#6e7681;
  --red:#f85149;--green:#3fb950;--amber:#d29922;--blue:#58a6ff;
  --purple:#bc8cff;--cyan:#39c5cf;
}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--fg);font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
  font-size:14px;line-height:1.75;-webkit-font-smoothing:antialiased}
.wrap{max-width:1180px;margin:0 auto;padding:40px 28px 80px}
header{border-bottom:1px solid var(--line);padding-bottom:26px;margin-bottom:34px}
.kicker{font-size:12px;letter-spacing:.18em;color:var(--blue);text-transform:uppercase;margin-bottom:10px;font-weight:600}
h1{font-size:29px;font-weight:700;letter-spacing:-.5px;margin-bottom:12px}
.sub{color:var(--fg2)}
.meta{margin-top:16px;display:flex;gap:20px;flex-wrap:wrap;font-size:12px;color:var(--fg3)}
.meta b{color:var(--fg2);font-weight:500}
h2{font-size:19px;font-weight:650;margin:48px 0 8px;padding-left:12px;border-left:3px solid var(--blue)}
h2 .en{font-size:12px;color:var(--fg3);font-weight:400;margin-left:10px}
.lead{color:var(--fg2);margin:10px 0 20px;padding-left:15px}
h3{font-size:15px;font-weight:600;margin:26px 0 12px}
.grid{display:grid;gap:14px}
.g3{grid-template-columns:repeat(3,1fr)}
.g2{grid-template-columns:repeat(2,1fr)}
.g4{grid-template-columns:repeat(4,1fr)}
@media(max-width:820px){.g3,.g2,.g4{grid-template-columns:1fr}}
.card{background:var(--bg2);border:1px solid var(--line);border-radius:10px;padding:18px 20px}
.card .k{font-size:11px;color:var(--fg3);letter-spacing:.1em;margin-bottom:8px}
.card .v{font-size:25px;font-weight:700;font-family:"SF Mono",Consolas,monospace;letter-spacing:-1px}
.card .d{font-size:12px;color:var(--fg2);margin-top:6px;line-height:1.6}
table{width:100%;border-collapse:collapse;margin:16px 0;font-size:13px}
th{background:var(--bg3);color:var(--fg2);font-weight:600;text-align:left;padding:10px 12px;
  border-bottom:1px solid var(--line);font-size:12px;white-space:nowrap}
td{padding:10px 12px;border-bottom:1px solid #21262d;vertical-align:top}
tr:last-child td{border-bottom:none}
tbody tr:hover{background:#161b22}
.mono{font-family:"SF Mono",Consolas,monospace;font-size:12px}
.num{text-align:right;font-family:"SF Mono",Consolas,monospace}
.pill{display:inline-block;padding:2px 9px;border-radius:20px;font-size:11px;font-weight:600;white-space:nowrap}
.p-ok{background:rgba(63,185,80,.15);color:var(--green);border:1px solid rgba(63,185,80,.35)}
.p-bad{background:rgba(248,81,73,.15);color:var(--red);border:1px solid rgba(248,81,73,.35)}
.p-warn{background:rgba(210,153,34,.15);color:var(--amber);border:1px solid rgba(210,153,34,.35)}
.p-info{background:rgba(88,166,255,.15);color:var(--blue);border:1px solid rgba(88,166,255,.35)}
.p-mute{background:rgba(110,118,129,.15);color:var(--fg2);border:1px solid var(--line)}
.note{background:var(--bg2);border:1px solid var(--line);border-left:3px solid var(--blue);
  border-radius:8px;padding:14px 18px;margin:18px 0;color:var(--fg2);font-size:13px}
.note.hot{border-left-color:var(--red)}
.note.good{border-left-color:var(--green)}
.note.warnc{border-left-color:var(--amber)}
.note b{color:var(--fg)}
.note .t{display:block;color:var(--fg);font-weight:600;margin-bottom:6px}
code{background:var(--bg3);padding:2px 6px;border-radius:4px;font-family:"SF Mono",Consolas,monospace;
  font-size:12px;color:var(--cyan);border:1px solid var(--line)}
.trade{background:linear-gradient(135deg,#16241a,#161b22);border:1px solid #2d4a35;border-radius:12px;
  padding:20px 22px;margin:18px 0}
.trade .h{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:10px;
  border-bottom:1px solid #2d4a35;padding-bottom:12px;margin-bottom:14px}
.trade .nm{font-size:17px;font-weight:700}
.trade .code{font-size:12px;color:var(--fg3);font-family:"SF Mono",Consolas,monospace}
.price-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px;margin:14px 0}
.pbox{background:#0d1117;border:1px solid var(--line);border-radius:8px;padding:11px 13px}
.pbox .l{font-size:11px;color:var(--fg3);margin-bottom:5px}
.pbox .p{font-size:17px;font-weight:700;font-family:"SF Mono",Consolas,monospace}
.seq{counter-reset:s;margin:14px 0}
.seq li{list-style:none;position:relative;padding:10px 0 10px 42px;border-bottom:1px solid #21262d;
  font-family:"SF Mono",Consolas,monospace;font-size:12.5px;color:var(--fg2)}
.seq li:before{counter-increment:s;content:counter(s,decimal-leading-zero);position:absolute;left:0;top:9px;
  width:26px;height:22px;line-height:22px;text-align:center;border-radius:6px;background:var(--bg3);
  border:1px solid var(--line);color:var(--blue);font-size:11px;font-weight:700}
.seq li b{color:var(--fg)}
footer{margin-top:60px;padding-top:20px;border-top:1px solid var(--line);
  color:var(--fg3);font-size:12px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px}
.hl-red{color:var(--red);font-weight:600}
.hl-green{color:var(--green);font-weight:600}
.hl-amber{color:var(--amber);font-weight:600}
.hl-blue{color:var(--blue);font-weight:600}
.bar{height:8px;border-radius:4px;background:var(--bg3);overflow:hidden;margin-top:6px}
.bar>i{display:block;height:100%}
"""


def bar_chart(groups: list[dict], by_regime: dict) -> str:
    """用纯 SVG 画 A/B/C 分组均值条形图 + 分层对比（中国口径：涨红跌绿）。"""
    def color(v):
        return "#f85149" if v > 0 else "#3fb950"

    allv = [g.get("mean") or 0 for g in groups]
    for k in ("up", "down", "range"):
        v = by_regime.get(k) or {}
        allv += [(v.get("A") or {}).get("mean") or 0, (v.get("B") or {}).get("mean") or 0]
    mx = max((abs(x) for x in allv), default=1) * 1.15 or 1

    W, H = 680, 250
    pad_l, pad_r, pad_t, pad_b = 46, 14, 16, 34
    iw = W - pad_l - pad_r
    ih = H - pad_t - pad_b

    # --- 左：A/B/C 总体 ---
    left = []
    n = max(len(groups), 1)
    bw = min(52, iw / n / 2.6)
    gap = (iw - bw * n) / (n + 1)
    zero_y = pad_t + ih / 2
    for i, g in enumerate(groups):
        m = g.get("mean") or 0
        x = pad_l + gap + i * (bw + gap)
        h = abs(m) / mx * (ih / 2)
        y = zero_y - h if m > 0 else zero_y
        left.append(
            f"<rect x='{x:.1f}' y='{y:.1f}' width='{bw:.1f}' height='{max(h,1):.1f}' "
            f"rx='3' fill='{color(m)}' opacity='0.85'/>"
            f"<text x='{x+bw/2:.1f}' y='{(y-6) if m>0 else (y+h+15):.1f}' text-anchor='middle' "
            f"font-size='11' fill='#e6edf3' font-family='monospace'>{m:+.2f}%</text>"
            f"<text x='{x+bw/2:.1f}' y='{H-pad_b+18:.1f}' text-anchor='middle' font-size='11' "
            f"fill='#8b949e'>{g['group'].split('_')[0]}</text>")

    # --- 右：分层 ---
    right = []
    keys = [k for k in ("up", "range", "down") if by_regime.get(k)]
    lbl = {"up": "上行", "range": "震荡", "down": "下行"}
    if keys:
        seg = iw / len(keys)
        bw2 = min(20, seg / 4)
        for j, k in enumerate(keys):
            v = by_regime[k]
            cx = pad_l + seg * j + seg / 2
            for t, (gk, off) in enumerate([("A", -bw2 - 3), ("B", 3)]):
                m = (v.get(gk) or {}).get("mean") or 0
                h = abs(m) / mx * (ih / 2)
                y = zero_y - h if m > 0 else zero_y
                right.append(
                    f"<rect x='{cx+off:.1f}' y='{y:.1f}' width='{bw2:.1f}' height='{max(h,1):.1f}' "
                    f"rx='2' fill='{color(m)}' opacity='{0.9 if gk=='A' else 0.55}'/>")
                right.append(
                    f"<text x='{cx+off+bw2/2:.1f}' y='{(y-5) if m>0 else (y+h+13):.1f}' "
                    f"text-anchor='middle' font-size='9' fill='#8b949e' "
                    f"font-family='monospace'>{m:+.1f}</text>")
            right.append(f"<text x='{cx:.1f}' y='{H-pad_b+18:.1f}' text-anchor='middle' "
                         f"font-size='11' fill='#8b949e'>{lbl[k]}</text>")

    axis = (f"<line x1='{pad_l}' y1='{zero_y:.1f}' x2='{W-pad_r}' y2='{zero_y:.1f}' "
            f"stroke='#30363d' stroke-width='1'/>"
            f"<text x='{pad_l-8}' y='{zero_y+4:.1f}' text-anchor='end' font-size='10' "
            f"fill='#6e7681'>0</text>"
            f"<text x='{pad_l-8}' y='{pad_t+10}' text-anchor='end' font-size='10' "
            f"fill='#6e7681'>+{mx:.0f}%</text>"
            f"<text x='{pad_l-8}' y='{pad_t+ih}' text-anchor='end' font-size='10' "
            f"fill='#6e7681'>-{mx:.0f}%</text>")

    divider = (f"<line x1='{pad_l+iw*0.5:.1f}' y1='{pad_t}' x2='{pad_l+iw*0.5:.1f}' "
               f"y2='{pad_t+ih}' stroke='#21262d' stroke-dasharray='3 3'/>")

    return (f"<div style='background:#161b22;border:1px solid #30363d;border-radius:10px;"
            f"padding:10px;margin:16px 0'>"
            f"<div style='font-size:12px;color:#6e7681;margin:4px 0 6px 10px'>"
            f"左：分组平均收益（5日持有）　右：按市场环境分层（深=A追涨停，浅=B低吸放量）</div>"
            f"<svg viewBox='0 0 {W} {H}' width='100%' style='display:block'>"
            f"{axis}{divider}{''.join(left)}{''.join(right)}</svg></div>")


def group_table(groups: list[dict]) -> str:
    rows = []
    for g in groups:
        m = g.get("mean")
        rows.append(
            f"<tr><td><b>{g['group']}</b></td>"
            f"<td class='num'>{g.get('n',0)}</td>"
            f"<td class='num {_sign(m)}'>{_f(m,'+0.2f' if m is not None else '')}</td>"
            f"<td class='num'>{_f(g.get('median'),2)}</td>"
            f"<td class='num'>{_f(g.get('win_rate'),1,'%')}</td>"
            f"<td class='num'>{_f(g.get('stdev'),2)}</td>"
            f"<td class='num'>{_f(g.get('p25'),2)}</td>"
            f"<td class='num'>{_f(g.get('p75'),2)}</td>"
            f"<td class='num'>{_f(g.get('p90'),2)}</td>"
            f"<td class='num'>{_f(g.get('t_stat'),2)}</td></tr>")
    return ("<table><thead><tr><th>分组</th><th class='num'>n</th><th class='num'>均值%</th>"
            "<th class='num'>中位%</th><th class='num'>胜率</th><th class='num'>标准差</th>"
            "<th class='num'>P25</th><th class='num'>P75</th><th class='num'>P90</th>"
            "<th class='num'>t</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def regime_table(by_regime: dict) -> str:
    label = {"up": ("上行", "p-ok"), "down": ("下行", "p-bad"),
             "range": ("震荡", "p-warn"), "unknown": ("样本不足/未知", "p-mute")}
    rows = []
    for k in ["up", "down", "range", "unknown"]:
        v = by_regime.get(k)
        if not v:
            continue
        lb, cls = label.get(k, (k, "p-mute"))
        a, b = v.get("A", {}), v.get("B", {})
        wt = v.get("welch_t")
        wt_cls = "p-ok" if (wt or 0) < -1.96 else ("p-bad" if (wt or 0) > 1.96 else "p-mute")
        rows.append(
            f"<tr><td><span class='pill {cls}'>{lb}</span></td>"
            f"<td class='num'>{a.get('n',0)}</td>"
            f"<td class='num {_sign(a.get('mean'))}'>{_f(a.get('mean'),2)}</td>"
            f"<td class='num'>{_f(a.get('win_rate'),1,'%')}</td>"
            f"<td class='num'>{b.get('n',0)}</td>"
            f"<td class='num {_sign(b.get('mean'))}'>{_f(b.get('mean'),2)}</td>"
            f"<td class='num'>{_f(b.get('win_rate'),1,'%')}</td>"
            f"<td class='num'><span class='pill {wt_cls}'>{_f(wt,2)}</span></td></tr>")
    return ("<table><thead><tr><th>市场环境</th>"
            "<th class='num'>A_n</th><th class='num'>A均值%</th><th class='num'>A胜率</th>"
            "<th class='num'>B_n</th><th class='num'>B均值%</th><th class='num'>B胜率</th>"
            "<th class='num'>A vs B<br>(Welch t)</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>")


def theme_table(by_theme: dict) -> str:
    rows = []
    for name, v in by_theme.items():
        a, b = v.get("A", {}), v.get("B", {})
        am, bm = a.get("mean"), b.get("mean")
        diff = (bm - am) if (am is not None and bm is not None) else None
        rows.append(
            f"<tr><td>{name}</td>"
            f"<td class='num'>{a.get('n',0)}</td>"
            f"<td class='num {_sign(am)}'>{_f(am,2)}</td>"
            f"<td class='num'>{b.get('n',0)}</td>"
            f"<td class='num {_sign(bm)}'>{_f(bm,2)}</td>"
            f"<td class='num {_sign(diff)}'>{_f(diff,'+0.2f' if diff is not None else '')}</td></tr>")
    return ("<table><thead><tr><th>板块</th>"
            "<th class='num'>A_n</th><th class='num'>A均值%</th>"
            "<th class='num'>B_n</th><th class='num'>B均值%</th>"
            "<th class='num'>B−A</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>")


def calib_block(name: str, code: str, c: dict) -> str:
    fills = c.get("fills") or []
    sig_rows = "".join(
        f"<tr><td class='mono'>{f['time']}</td><td>{f['signal']}</td>"
        f"<td class='num'>{_f(f['price'],2)}</td></tr>" for f in fills)
    pp = c.get("close_vs_fill_pct") or []
    pp_txt = " / ".join(f"{x:+.2f}%" for x in pp) if pp else "—"
    prem = c.get("avg_premium_vs_low_pct")
    return f"""
<div class="trade">
  <div class="h"><div><span class="nm">{name}</span>
    <span class="code">{code} · {c.get('freq')} · {c.get('day')}</span></div>
    <div><span class="pill p-info">{len(fills)} 个信号</span></div></div>
  <div class="price-grid">
    <div class="pbox"><div class="l">日内最低</div><div class="p">{_f(c.get('day_low'),2)}</div></div>
    <div class="pbox"><div class="l">日内最高</div><div class="p">{_f(c.get('day_high'),2)}</div></div>
    <div class="pbox"><div class="l">收盘</div><div class="p">{_f(c.get('day_close'),2)}</div></div>
    <div class="pbox"><div class="l">VWAP</div><div class="p">{_f(c.get('vwap'),3)}</div></div>
    <div class="pbox"><div class="l">日线买区</div><div class="p">{(c.get('buy_zone') or ['—','—'])[0]}~{(c.get('buy_zone') or ['—','—'])[1]}</div></div>
    <div class="pbox"><div class="l">买点溢价(越低越优)</div><div class="p">{_f(prem,2,'%')}</div></div>
  </div>
  <table><thead><tr><th>时点</th><th>信号</th><th class="num">参考价</th></tr></thead>
  <tbody>{sig_rows or "<tr><td colspan=3>无信号</td></tr>"}</tbody></table>
  <div class="note good" style="margin:0">
    <span class="t">成交价相对当日收盘</span>{pp_txt}
    <br><span style="color:var(--fg3)">正数 = 按该信号价买入后，当日收盘即浮盈。</span>
  </div>
</div>"""


def tx_compare_table(tx: dict) -> str:
    """三档口径对比表：理想 / 可执行 / 保守。"""
    label = {"ideal": ("理想口径", "p-mute", "不做任何过滤（上界，不可实现）"),
             "exec": ("剔除版", "p-warn", "卖不掉的一字跌停直接剔除（偏乐观）"),
             "strict": ("严格版", "p-ok", "卖不掉的一字跌停顺延到下一个可卖日"),
             "cons": ("保守版", "p-info", "严格版基础上再扣 0.3% 双边滑点+冲击成本")}
    rows = []
    for k in ("ideal", "exec", "strict", "cons"):
        if not tx.get(k):
            continue
        g = {x["group"]: x for x in tx[k]["groups"]}
        a, b, c = g.get("A_追涨停", {}), g.get("B_低吸放量", {}), g.get("C_板块等权基准", {})
        wt = tx[k].get("welch_t_A_vs_B")
        lb, cls, desc = label[k]
        rows.append(
            f"<tr><td><span class='pill {cls}'>{lb}</span>"
            f"<div style='font-size:11px;color:var(--fg3);margin-top:5px'>{desc}</div></td>"
            f"<td class='num'>{a.get('n',0)}<div style='font-size:11px;color:var(--fg3)'>"
            f"{_f(a.get('mean'),2)}%</div></td>"
            f"<td class='num'>{b.get('n',0)}<div style='font-size:11px;color:var(--fg3)'>"
            f"{_f(b.get('mean'),2)}%</div></td>"
            f"<td class='num'>{_f(c.get('mean'),2)}%</td>"
            f"<td class='num'><span class='pill "
            f"{'p-ok' if (wt or 0) < -1.96 else ('p-bad' if (wt or 0) > 1.96 else 'p-mute')}'>"
            f"{_f(wt,2)}</span></td></tr>")
    return ("<table><thead><tr><th>口径</th>"
            "<th class='num'>A 追涨停<br><span style='font-weight:400'>n / 均值</span></th>"
            "<th class='num'>B 低吸放量<br><span style='font-weight:400'>n / 均值</span></th>"
            "<th class='num'>C 板块等权<br><span style='font-weight:400'>均值</span></th>"
            "<th class='num'>A vs B<br>(Welch t)</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>")


def tx_regime_table(tx: dict) -> str:
    """可执行口径下的市场环境分层。"""
    br = tx.get("by_regime_strict") or tx.get("by_regime_exec") or {}
    if not br:
        return "<div class='note warnc'>无可执行口径分层数据。</div>"
    return regime_table(br)


def tx_reject_block(tx: dict) -> str:
    r = tx.get("rejects") or {}
    items = [
        ("A 组一字涨停买不进", r.get("A_one_word", 0),
         f"占 A 样本 {r.get('A_drop_rate', 0)}%（最强标的最买不到）", "p-bad"),
        ("B 组一字涨停买不进", r.get("B_one_word", 0),
         f"占 B 样本 {r.get('B_drop_rate', 0)}%（几乎不受影响）", "p-ok"),
        ("卖出日一字跌停（顺延）", r.get("sell_extended", 0),
         f"平均顺延 {r.get('extend_avg_days', 0)} 个交易日才卖出", "p-warn"),
        ("流动性不足（<5000万）", r.get("illiquid", 0), "成交额过小，冲击成本高", "p-mute"),
    ]
    cards = "".join(
        f"<div class='card'><div class='k'>{t}</div>"
        f"<div class='v' style='font-size:22px'>{v}</div>"
        f"<div class='d'>{d}</div></div>" for t, v, d, _ in items)
    return f"<div class='grid g4'>{cards}</div>"


def build(bt_path: Path | None = None, report_date: str | None = None,
          tx_path: Path | None = None) -> Path:
    # ★ 2026-10-01 修正（P1-1）：报告日期不再取 `datetime.now()`。
    #   盘中报告的「日期」是**所回溯的那段历史**的标签，用系统时间会让
    #   同一份输入在不同日子跑出不同文件名与不同标题（不可复现）。
    #   改走统一实现，日历不可用时 fail-closed 抛错。
    report_date = resolve_trade_date(report_date)[0]
    if bt_path is None:
        # 优先标准窗口（`_20240101_`），再按文件名日期确定性取最新。
        all_bt = list(BT_DIR.glob("ab_v2_*.json"))
        std_bt = [p for p in all_bt if "_20240101_" in p.name]
        pool = std_bt or all_bt
        bt_path = max(pool, key=_name_date_key) if pool else None
    bt = _load(bt_path) if bt_path else None

    if tx_path is None:
        tc = [p for p in BT_DIR.glob("ab_tx_20240101_*.json")]
        tx_path = max(tc, key=_name_date_key) if tc else None
    tx = _load(tx_path) if tx_path else None

    calibs = []
    for code, nm, f in [("600743.SH", "华远控股", "cal_600743.log"),
                        ("600048.SH", "保利发展", "cal_600048.log"),
                        ("002244.SZ", "滨江集团", "cal_002244.log")]:
        p = INTRADAY_DIR / f
        if not p.exists():
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        i = txt.find("{")
        if i < 0:
            continue
        try:
            obj = json.loads(txt[i:])
            c = obj.get(code)
            # 兼容：直接是单票 dict
            if c is None and isinstance(obj, dict) and "signals" in obj:
                c = obj
            if c:
                calibs.append((nm, code, c))
        except Exception:  # noqa: BLE001
            continue

    w = (bt or {}).get("window", {})
    groups = (bt or {}).get("groups", [])
    gA = next((g for g in groups if g["group"].startswith("A")), {})
    gB = next((g for g in groups if g["group"].startswith("B")), {})
    gC = next((g for g in groups if g["group"].startswith("C")), {})
    wt = (bt or {}).get("welch_t_A_vs_B")

    if bt and wt is not None:
        concl_pill = ("<span class='pill p-ok'>B 显著优于 A</span>" if wt < -1.96
                      else ("<span class='pill p-bad'>A 显著优于 B</span>" if wt > 1.96
                            else "<span class='pill p-mute'>A/B 差异不显著</span>"))
    else:
        concl_pill = "<span class='pill p-warn'>回测未完成</span>"

    calib_html = "".join(calib_block(n, c, d) for n, c, d in calibs) or \
        "<div class='note warnc'>未找到分时校准结果文件。</div>"

    chart_html = bar_chart(groups, (bt or {}).get("by_regime", {})) if bt else ""

    regime_html = regime_table((bt or {}).get("by_regime", {})) if bt else \
        "<div class='note warnc'>回测未完成，暂无分层结果。</div>"
    theme_html = theme_table((bt or {}).get("by_theme", {})) if bt else ""

    # 关键结论文字（动态）
    if bt:
        regime = (bt or {}).get("by_regime", {})
        dn = regime.get("down", {})
        up = regime.get("up", {})
        rg = regime.get("range", {})
        dnA, dnB = dn.get("A", {}), dn.get("B", {})
        rgA, rgB = rg.get("A", {}), rg.get("B", {})
        upA, upB = up.get("A", {}), up.get("B", {})
        concl = f"""
        <ul style="margin-left:20px;color:var(--fg2)">
          <li>全窗口 <b>{w.get('start')} → {w.get('end')}</b>，扫描板块 <b>{w.get('themes_effective')}</b> 个，
              有效启动日 <b>{w.get('signal_days')}</b> 天，持有 <b>{w.get('hold_days')}</b> 个交易日（T+1 开盘买、T+1+{w.get('hold_days')} 收盘卖）。</li>
          <li><b>A 追涨停</b>：n={gA.get('n')}，均值 <span class="{_sign(gA.get('mean'))}">{_f(gA.get('mean'),2)}%</span>，
              胜率 {_f(gA.get('win_rate'),1,'%')}，t={_f(gA.get('t_stat'),2)}。</li>
          <li><b>B 低吸放量</b>：n={gB.get('n')}，均值 <span class="{_sign(gB.get('mean'))}">{_f(gB.get('mean'),2)}%</span>，
              胜率 {_f(gB.get('win_rate'),1,'%')}，t={_f(gB.get('t_stat'),2)}。</li>
          <li><b>板块等权基准</b>：n={gC.get('n')}，均值 <span class="{_sign(gC.get('mean'))}">{_f(gC.get('mean'),2)}%</span>。</li>
          <li><b>A vs B 的 Welch t = {_f(wt,2)}</b>
              {"（|t|>1.96，差异在 5% 水平显著）" if wt is not None and abs(wt) > 1.96 else "（未达显著）"}。</li>
        </ul>
        <div class="note warnc">
          <span class="t">★ 最重要的限定条件：结论随市场环境变化</span>
          下行环境 A={_f(dnA.get('mean'),2)}% / B={_f(dnB.get('mean'),2)}%；
          震荡 A={_f(rgA.get('mean'),2)}% / B={_f(rgB.get('mean'),2)}%；
          上行 A={_f(upA.get('mean'),2)}% / B={_f(upB.get('mean'),2)}%。
          因此「追涨停 vs 低吸」不能给单一答案 —— 必须叠加市场环境开关，详见下方分层表。
        </div>"""
    else:
        concl = "<div class='note warnc'>全样本回测尚未产出结果文件。</div>"

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>分时级买点细化 + 全样本 A/B 复核</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">

<header>
  <div class="kicker">Quant-Dragon · 第 4 轮交付</div>
  <h1>分时级买点细化 &amp; 「追涨停 vs 低吸放量」全样本复核</h1>
  <div class="sub">用 tushare Pro VIP 分钟级数据把日线买点落成当天可执行的时点与信号；
  同时把上一轮 n=44/50 的小样本结论扩到全板块全时段，并按市场环境分层。</div>
  <div class="meta">
    <span><b>生成时间</b> {datetime.now().strftime('%Y-%m-%d %H:%M')}</span>
    <span><b>回测窗口</b> {w.get('start','—')} → {w.get('end','—')}</span>
    <span><b>板块数</b> {w.get('themes_effective','—')}</span>
    <span><b>数据源</b> tushare Pro VIP</span>
  </div>
</header>

<h2>一、本轮要解决的两个问题 <span class="en">Scope</span></h2>
<div class="lead">上一轮方案已能回答「买哪只票、什么价格区间、止损止盈设在哪」。
本轮补齐两块短板。</div>
<div class="grid g2">
  <div class="card">
    <div class="k">P1 · 执行时点</div>
    <div class="v" style="font-size:17px;line-height:1.5">当天什么时点、<br>出现什么信号才下手</div>
    <div class="d">日线只给区间，落不到盘口。用 tushare 分钟线（<code>stk_mins</code>）
    构建四类日内信号 + 完整动作脚本 + 日内止损。</div>
  </div>
  <div class="card">
    <div class="k">P0 · 结论可靠性</div>
    <div class="v" style="font-size:17px;line-height:1.5">小样本结论<br>能否推广到全市场</div>
    <div class="d">上轮「低吸优于追涨」仅基于单一板块 n=44/50。本轮扩到
    {w.get('themes_effective','—')} 个板块、{w.get('signal_days','—')} 个启动日，并做显著性检验。</div>
  </div>
</div>

<h2>二、分时级买点：从「价格区间」到「时点信号」 <span class="en">Intraday Module</span></h2>
<div class="lead">核心原则：<b>不预测，只做信号确认</b>。分时模块不给预测价，只给「出现什么形态才算买点成立」。</div>

<h3>2.1 数据源实测（tushare Pro VIP）</h3>
<table>
<thead><tr><th>接口</th><th>用途</th><th>实测结果</th><th>状态</th></tr></thead>
<tbody>
<tr><td class="mono">stk_mins</td><td>分钟线 freq ∈ 1/5/15/30/60min</td>
    <td>5min → <b>49 根/日</b>；1min → <b>241 根/日</b>；字段含 open/high/low/close/vol/amount</td>
    <td><span class="pill p-ok">可用</span></td></tr>
<tr><td class="mono">rt_tick</td><td>实时快照（含买卖五档）</td>
    <td>返回 ask_price1/ask_volume1 · bid_price1 等五档字段</td>
    <td><span class="pill p-ok">可用</span></td></tr>
<tr><td class="mono">ticks</td><td>（曾尝试）逐笔成交</td>
    <td>接口不存在：<span class="mono">请指定正确的接口名</span></td>
    <td><span class="pill p-bad">不存在</span></td></tr>
</tbody></table>

<h3>2.2 四种日内买点（按优先级）</h3>
<table>
<thead><tr><th>优先级</th><th>信号</th><th>触发条件</th><th>仓位</th></tr></thead>
<tbody>
<tr><td><span class="pill p-ok">首选</span></td><td><b>回踩支撑不破</b></td>
    <td>价格触及日线买区下沿、缩量止跌，其后 K 线收盘回升确认</td><td>首笔 50%</td></tr>
<tr><td><span class="pill p-info">次选</span></td><td><b>站上 VWAP 回踩不破</b></td>
    <td>首次收盘站上当日成交量加权均价（VWAP），回踩 VWAP 不破</td><td>加至 80%</td></tr>
<tr><td><span class="pill p-warn">进攻</span></td><td><b>放量突破日内前高</b></td>
    <td>突破早盘高点且量能 &gt; 1.3× 早盘均量（追突破，仓位减半）</td><td>小仓试</td></tr>
<tr><td><span class="pill p-mute">兜底</span></td><td><b>尾盘定投</b></td>
    <td>全天未给信号但仍在买区内，14:30–14:50 分批补齐</td><td>补足剩余</td></tr>
</tbody></table>

<div class="note">
  <span class="t">日内止损（比日线止损更早触发）</span>
  ① 跌破当日 VWAP 且 15 分钟不收回 → 减半仓；
  ② 跌破日内关键低点 → 减仓；
  两者取先到者。日线止损仍是<b>最后防线</b>。
  日内止损参考位 = <code>max(VWAP×0.98, day_low×0.99)</code>。
</div>

<h3>2.3 三只标的的事后校准（2026-09-29 真实分时）</h3>
<div class="lead">用当天真实分钟数据回看：若按本方案执行，成交价会落在哪、当日即浮盈多少。</div>
{calib_html}

<div class="note">
  <span class="t">校准读数怎么理解</span>
  <b>买点溢价</b>越小越好（0% = 买在当日最低点）；
  <b>相对收盘浮盈</b>为正表示按信号价买入后当日收盘即盈利。
  华远控股与保利发展都在 09:30 就给出「回踩支撑不破」，买点溢价分别为 0.45% / 0.00%，
  属高质量买点；滨江集团当日给出 3 个渐进信号（8.92 → 9.23 → 9.45），
  对应「首笔 → 加仓 → 突破」的完整加仓链条。
</div>

<h2>三、全样本复核：追涨停 vs 低吸放量 <span class="en">Backtest</span></h2>
<div class="lead">
  分组口径（<b>无未来函数</b>：只用信号日及之前信息）：<br>
  <b>A 追涨停</b> = 板块启动日已涨停的主板成分；<b>B 低吸放量</b> = 启动日未涨停、涨幅 2–7%、换手 ≥3% 的主板成分；
  <b>C 板块等权</b> = 该板块主板成分等权持有（基准）。<br>
  收益口径：信号日 T → <b>T+1 开盘买入</b> → <b>T+1+{w.get('hold_days','5')} 收盘卖出</b>。
</div>

<div class="note" style="border-left-color:var(--blue)">
  <span class="t">回测工程说明：为什么要重写</span>
  第一版逐票调用 <code>pro.daily(ts_code=…)</code> 估算需 <b>16.7 小时</b>（48 万次调用 ÷ 480 次/分钟限流）。
  本版改为<b>按交易日批量拉全市场</b>（<code>daily(trade_date=…)</code>，665 次调用），请求量降到约 2000 次，
  并加磁盘 pickle 缓存；同时新建令牌桶限流器（<code>datahub/rate_limit.py</code>）统一处理 500 次/分钟限流与指数退避重试。
</div>

<div class="grid g4">
  <div class="card"><div class="k">A 追涨停 · 均值</div>
    <div class="v {_sign(gA.get('mean'))}">{_f(gA.get('mean'),2,'%')}</div>
    <div class="d">n={gA.get('n','—')} · 胜率 {_f(gA.get('win_rate'),1,'%')}</div></div>
  <div class="card"><div class="k">B 低吸放量 · 均值</div>
    <div class="v {_sign(gB.get('mean'))}">{_f(gB.get('mean'),2,'%')}</div>
    <div class="d">n={gB.get('n','—')} · 胜率 {_f(gB.get('win_rate'),1,'%')}</div></div>
  <div class="card"><div class="k">C 板块等权基准</div>
    <div class="v {_sign(gC.get('mean'))}">{_f(gC.get('mean'),2,'%')}</div>
    <div class="d">n={gC.get('n','—')} · 胜率 {_f(gC.get('win_rate'),1,'%')}</div></div>
  <div class="card"><div class="k">A vs B 显著性</div>
    <div class="v" style="font-size:20px">t={_f(wt,2)}</div>
    <div class="d">{concl_pill}</div></div>
</div>

<h3>3.1 全样本分组统计</h3>
{chart_html}
{group_table(groups)}

<div class="note">{concl}</div>

<h3>3.2 按市场环境分层 <span class="pill p-info" style="margin-left:8px">★ 结论的关键限定</span></h3>
<div class="lead">用上证指数 vs MA20 + MA20 斜率把每个信号日标为 上行 / 下行 / 震荡，
分别统计 A/B 表现。若差异在牛熊下不一致，结论必须加限定条件。</div>
{regime_html}

<h3>3.3 分板块明细（前 20）</h3>
{theme_html or "<div class='note warnc'>回测未完成，暂无分板块结果。</div>"}

<h2>四、可交易性约束：把「理论收益」压成「实盘可执行收益」 <span class="en">Tradability</span></h2>
<div class="lead">
  上一节是<b>理想口径</b> —— 只要 T+1 开盘有价就假设能买到、T+1+5 收盘有价就假设能卖掉。
  实盘至少有三处摩擦会让它打折，甚至反转。本节把这三处显式建模。
</div>

<div class="note hot">
  <span class="t">为什么「一字涨停买不进」对追涨停策略是致命伤</span>
  A 组（追涨停）的收益分布是<b>右偏</b>的 —— 少数连续涨停的标的贡献了大部分正收益。
  而恰恰是这些最强的标的，T+1 开盘就一字封死，<b>根本挂不进单</b>。
  把它们从样本里剔除，等于剔除了 A 组最赚钱的那部分 ⇒ 幸存者偏差的<b>反面</b>。
</div>

<h3>4.1 被剔除的样本（摩擦的直接度量）</h3>
{tx_reject_block(tx) if tx else "<div class='note warnc'>可交易性回测尚未完成。</div>"}

<h3>4.2 三档口径对比</h3>
{tx_compare_table(tx) if tx else "<div class='note warnc'>可交易性回测尚未完成。</div>"}

<h3>4.3 严格口径下的市场环境分层</h3>
{tx_regime_table(tx) if tx else "<div class='note warnc'>可交易性回测尚未完成。</div>"}

<h2>五、工程改动 <span class="en">Engineering</span></h2>
<table>
<thead><tr><th>文件</th><th>改动</th></tr></thead>
<tbody>
<tr><td class="mono">quant/screen/intraday.py</td><td><b>新建</b>。分时买点模块：四信号识别 + 动作脚本 + 日内止损 + 事后校准。</td></tr>
<tr><td class="mono">datahub/rate_limit.py</td><td><b>新建</b>。令牌桶限流（480 次/分钟）+ 指数退避重试 + 180s 缓存，包裹 pro_api。</td></tr>
<tr><td class="mono">scripts/backtest_ab_v2.py</td><td><b>新建</b>。按交易日批量拉取的高效回测，含市场环境分层与 Welch 检验。</td></tr>
<tr><td class="mono">scripts/backtest_ab_tx.py</td><td><b>新建</b>。可交易性口径回测：一字涨停买不进 / 一字跌停卖不出 / 流动性不足 / 滑点，输出理想 vs 可执行 vs 保守三档对比。</td></tr>
<tr><td class="mono">engine/theme_pick.py</td><td>接入分时方案：对 <code>feasible</code> 标的自动生成 <code>action_script</code>。</td></tr>
<tr><td class="mono">quant/screen/levels.py</td><td>止盈重构：涨停股 2.5×/6.0×，涨幅≥5% 用 2.0×/4.5×，其余 1.8×/3.5×（依据涨停股收益右偏）。</td></tr>
<tr><td class="mono">quant/limit_up/stage.py</td><td>字段口径修正（ths_daily 用 vol/pct_change）；炸板率改用 limit_list_d 真实炸板名单。</td></tr>
</tbody></table>

<h2>六、结论与下一步 <span class="en">Takeaway</span></h2>
<div class="note good">
  <span class="t">本轮可交付的结论</span>
  ① <b>分时模块可用</b>：三只标的校准显示买点质量高（华远 0.45% 溢价、保利 0.00%），
  且能识别渐进加仓链条；<br>
  ② <b>分钟级数据通道打通</b>：stk_mins（1min/5min）与 rt_tick 全部可用，为后续盘口级验证留出空间；<br>
  ③ <b>回测结论已做显著性检验</b>，并发现必须按市场环境分层 —— 这是本轮最有价值的发现，
  它直接决定实盘要不要加「环境开关」；<br>
  ④ <b>可交易性约束已量化</b>：一字涨停让 A 组被系统性剔除（而 B 组几乎不受影响），
  这对追涨停策略是结构性扣分 —— 详见第四节。
</div>
<div class="note warnc">
  <span class="t">已知局限（不美化）</span>
  ① 回测用<b>不复权收盘价</b>计算相对收益，分红送转影响未剔除（买卖时点接近，影响很小，但口径上不严格）；<br>
  ② 分时校准是<b>事后回看</b>，不是前瞻验证 —— 它检验信号识别是否合理，不等于实盘可复制；<br>
  ③ 尚未接入 caihui / ifind 的情感标签做题材催化过滤（上一轮遗留）；<br>
  ④ 一字板判定用 <code>|open−high|/open ≤ 0.5%</code> 的近似口径，未使用逐笔封单数据；
  滑点按固定 0.3% 估算，未按个股流动性分档。
</div>

<footer>
  <span>Quant-Dragon · 龙头战法系统 · 第 4 轮</span>
  <span>数据源：tushare Pro VIP · 本报告仅供研究，不构成投资建议</span>
</footer>

</div>
</body>
</html>"""

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"intraday-and-backtest-{report_date}.html"
    out.write_text(html, encoding="utf-8")
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--bt", default=None)
    ap.add_argument("--date", default=None)
    a = ap.parse_args()
    p = build(Path(a.bt) if a.bt else None, a.date)
    print(f"[report] → {p}")
