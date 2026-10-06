#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成「盘中实盘操作建议」HTML 报告。

输入：data/live/live_*.json（由 scripts/live_today.py 产出）
输出：reports/live-action-<date>.html
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LIVE_DIR = ROOT / "data" / "live"
OUT_DIR = ROOT / "reports"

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
@media(max-width:820px){.g3,.g2{grid-template-columns:1fr}}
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
.stock{background:var(--bg2);border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin:14px 0}
.stock.buy{border-color:#2d4a35;background:linear-gradient(135deg,#16241a,#161b22)}
.stock.skip{opacity:.72}
.stock .h{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:10px;
  border-bottom:1px solid #21262d;padding-bottom:11px;margin-bottom:13px}
.stock .nm{font-size:17px;font-weight:700}
.stock .code{font-size:12px;color:var(--fg3);font-family:"SF Mono",Consolas,monospace}
.pg{display:grid;grid-template-columns:repeat(auto-fit,minmax(118px,1fr));gap:10px;margin:12px 0}
.pbox{background:#0d1117;border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.pbox .l{font-size:11px;color:var(--fg3);margin-bottom:4px}
.pbox .p{font-size:16px;font-weight:700;font-family:"SF Mono",Consolas,monospace}
.verdict{margin-top:11px;font-size:13px;font-weight:600}
footer{margin-top:60px;padding-top:20px;border-top:1px solid var(--line);
  color:var(--fg3);font-size:12px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px}
.hl-red{color:var(--red);font-weight:600}
.hl-green{color:var(--green);font-weight:600}
.hl-amber{color:var(--amber);font-weight:600}
.hl-blue{color:var(--blue);font-weight:600}
"""


def _f(x, d=2):
    if x in (None, "", "—"):
        return "—"
    try:
        return f"{float(x):.{d}f}"
    except Exception:  # noqa: BLE001
        return str(x)


def _pct(x):
    if x is None:
        return "—"
    try:
        v = float(x)
    except Exception:  # noqa: BLE001
        return "—"
    cls = "hl-red" if v > 0 else ("hl-green" if v < 0 else "")
    return f"<span class='{cls}'>{v:+.2f}%</span>"


def stock_card(c: dict) -> str:
    s = c.get("live") or {}
    pb = c.get("plan_buy") or [None, None]
    is_buy = c["verdict_cls"] == "ok"
    cls = "buy" if is_buy else ("skip" if c["verdict_cls"] in ("bad", "mute") else "")
    vcls = {"ok": "p-ok", "bad": "p-bad", "warn": "p-warn", "mute": "p-mute"}.get(
        c["verdict_cls"], "p-mute")
    tier_cls = "p-ok" if c.get("tier") == "推荐" else "p-mute"

    return f"""
<div class="stock {cls}">
  <div class="h">
    <div><span class="nm">{c.get('name') or '—'}</span>
      <span class="code">{c.get('ts_code')} · {c.get('theme') or '—'} · {c.get('stage_cn') or '—'}</span></div>
    <div><span class="pill {tier_cls}">{c.get('tier')}</span>
      <span class="pill {vcls}" style="margin-left:6px">{c['verdict']}</span></div>
  </div>
  <div class="pg">
    <div class="pbox"><div class="l">现价</div><div class="p">{_f(s.get('price'))}</div></div>
    <div class="pbox"><div class="l">涨跌幅</div><div class="p">{_pct(s.get('pct_chg'))}</div></div>
    <div class="pbox"><div class="l">今开</div><div class="p">{_f(s.get('open'))}</div></div>
    <div class="pbox"><div class="l">今日高/低</div><div class="p">{_f(s.get('high'))} / {_f(s.get('low'))}</div></div>
    <div class="pbox"><div class="l">计划买区</div><div class="p">{_f(pb[0])} ~ {_f(pb[1])}</div></div>
    <div class="pbox"><div class="l">计划止损</div><div class="p">{_f(c.get('plan_stop'))}</div></div>
  </div>
  <div class="verdict">{c['verdict']}</div>
</div>"""


def calendar_note(cal: dict) -> str:
    """交易日历风险提示 —— 由 data/live/*.json 的 calendar 字段渲染。

    ★ 原先这里是硬编码文字（"2026-09-30 是节前最后一个交易日，10/1–10/8 休市"），
      换一个日期重跑就会输出与事实不符的结论。现在全部由 trade_cal 实测值驱动。
    """
    if not cal:
        return ("<div class='note'><span class='t'>交易日历</span>"
                "本次运行未取到日历数据（详见 data/live 里的 calendar 字段）。</div>")
    nxt = cal.get("next_trade_date") or "—"
    after = cal.get("following_trade_date") or "—"
    idle = int(cal.get("idle_days") or 0)      # 下一交易日 → 再下一个交易日
    gap = int(cal.get("gap_days") or 0)        # 今天 → 下一交易日
    if idle >= 4:
        return (f"<div class='note warnc'>"
                f"<span class='t'>★ 关键事实：下一交易日之后有 {idle} 天休市</span>"
                f"下一交易日 <b>{nxt}</b>，其后要到 <b>{after}</b> 才再次开市。"
                f"任何在 {nxt} 买入的仓位都要<b>承担 {idle} 天休市风险</b>——"
                f"期间外盘波动、政策消息都无法及时反应，且<b>无法止损</b>。<br>"
                f"系统默认建议：<b>仓位轻、不追高，把子弹留到 {after} 开盘看方向</b>。</div>")
    if gap >= 4:
        return (f"<div class='note warnc'>"
                f"<span class='t'>★ 关键事实：距下一个可交易日还有 {gap} 天休市</span>"
                f"下一个可交易日是 <b>{nxt}</b>，其后一个交易日 <b>{after}</b>"
                f"（持仓风险仅 {idle} 天）。<br>"
                f"但请注意：<b>本报告的价格与买区来自休市前的快照，{gap} 天后可能已失效</b>——"
                f"届时务必以当日实时价重新对照买区，不要照搬旧价位挂单。</div>")
    return (f"<div class='note'><span class='t'>交易日历</span>"
            f"下一交易日 <b>{nxt}</b>，其后一个交易日 <b>{after}</b>"
            f"（间隔 {idle} 个自然日）—— 无休市断档风险。</div>")


def takeaway(stages: dict, cards: list[dict], cal: dict) -> str:
    """今日结论 —— 全部由 stages / cards / calendar 推导，不再写死。"""
    buyable = [k for k, v in stages.items() if v.get("buy_allowed")]
    nobuy = [(k, (v.get("stage_cn") or "?")) for k, v in stages.items()
             if v.get("buy_allowed") is False]
    ok = [c for c in cards if c.get("verdict_cls") == "ok"]
    bad = [c for c in cards if c.get("verdict_cls") == "bad"]
    rec = [c for c in cards if c.get("tier") == "推荐"]

    t1 = (f"跟踪 <b>{len(stages)}</b> 个题材，处于可买阶段（启动/发酵期）的是："
          f"<b>{'、'.join(buyable)}</b>。" if buyable
          else f"跟踪 <b>{len(stages)}</b> 个题材，<b>没有任何题材处于可买阶段</b>。")
    if nobuy:
        t1 += "其余（" + "、".join(f"{k}={v}" for k, v in nobuy) + "）系统判定不可买。"

    t2 = (f"候选 <b>{len(cards)}</b> 只（其中「推荐」{len(rec)} 只），"
          f"实时价仍在计划买区内的 <b>{len(ok)}</b> 只"
          + (f"：{'、'.join(c.get('name') or c['ts_code'] for c in ok)}。" if ok else "。")
          + (f"已跌破买区、不再参与的有 {len(bad)} 只。" if bad else ""))

    idle = int(cal.get("idle_days") or 0)
    gap = int(cal.get("gap_days") or 0)
    after = cal.get("following_trade_date") or "下一交易日"
    if idle >= 4:
        t3 = (f"下一交易日之后有 <b>{idle} 天休市</b>，买入即承担无法止损的隔期风险，"
              f"需按「持币过节 / 持股过节」重新权衡。")
        t4 = f"若无特别理由，<b>不新开仓</b>，把子弹留到 {after} 开盘后看方向。"
    elif gap >= 4:
        t3 = (f"距下一个可交易日还有 <b>{gap} 天休市</b>，本报告的价位在复市时可能已失效，"
              f"必须用当日实时价重新对照买区。")
        t4 = "复市首日先观察开盘承接再决定，不照搬旧价位挂单；本报告价位是风险预算，不是价格预测。"
    else:
        t3 = "交易日历无休市断档，按计划买区与分时信号正常执行即可。"
        t4 = ("严格按「买区内才动手、跌破止损无条件走」执行；"
              "本报告价位是风险预算，不是价格预测。")

    return (f"<div class='note good'><span class='t'>给浩哥的操作建议</span>"
            f"① <b>题材层面</b>：{t1}<br>"
            f"② <b>标的层面</b>：{t2}<br>"
            f"③ <b>时机层面</b>：{t3}<br>"
            f"④ <b>建议</b>：{t4}</div>")


def _live_key(p: Path) -> tuple[str, str, str]:
    """从 `live_<YYYYMMDD>_<HHMM>.json` 取 (日期, 时分, 文件名)。

    ★ 2026-10-06 修正（P1-C）：输入选择原先按 `st_mtime` 排序取最新 ——
      与 `build_intraday_report.py` 的 P1-1 是**同一类缺陷**：mtime 在
      `git checkout` / 解压 / 复制整个目录后会整体改变，同一批产物可能选出
      **不同的输入文件**（报告不可复现）。那张报告当时已修，这里**漏改**，
      本次补齐：改为按**文件名里的日期 + 时分**确定性排序，文件名兜底保证唯一。
    """
    m = re.search(r"_(\d{8})_(\d{4})", p.stem)
    if m:
        return (m.group(1), m.group(2), p.name)
    m = re.search(r"(\d{8})", p.stem)
    return (m.group(1) if m else "", "", p.name)


def _pick_live(report_date: str | None = None) -> Path | None:
    """确定性选出 live 快照：优先**日期等于 report_date** 的最新一份，
    否则取**日期最大**的一份（同日多份由时分 + 文件名决定，不依赖文件系统顺序）。"""
    cands = sorted(LIVE_DIR.glob("live_*.json"), key=_live_key)
    if not cands:
        return None
    if report_date:
        same = [p for p in cands if _live_key(p)[0] == str(report_date)]
        if same:
            return same[-1]
    return cands[-1]


def build(live_path: Path | None = None, report_date: str | None = None) -> Path:
    report_date = report_date or datetime.now().strftime("%Y%m%d")
    if live_path is None:
        live_path = _pick_live(report_date)
    d = json.loads(live_path.read_text(encoding="utf-8")) if live_path else None
    if not d:
        raise SystemExit("未找到 live_*.json，请先运行 scripts/live_today.py")

    cards = d.get("cards") or []
    stages = d.get("stages") or {}
    cal = d.get("calendar") or {}
    buyable = [c for c in cards if c.get("verdict_cls") == "ok"]
    watch = [c for c in cards if c.get("verdict_cls") in ("warn", "mute")]
    drop = [c for c in cards if c.get("verdict_cls") == "bad"]

    stage_rows = "".join(
        f"<tr><td><b>{k}</b></td><td>{v.get('stage_cn') or '—'}</td>"
        f"<td>{'<span class=\"pill p-ok\">可买</span>' if v.get('buy_allowed') else '<span class=\"pill p-bad\">不可买</span>'}</td>"
        f"<td class='num'>{v.get('position_hint')}</td></tr>"
        for k, v in stages.items())

    cards_html = "".join(stock_card(c) for c in cards) or "<div class='note warnc'>无标的。</div>"

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>盘中操作建议 {report_date}</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">

<header>
  <div class="kicker">Quant-Dragon · 盘中执行</div>
  <h1>今日操作建议 · {report_date}</h1>
  <div class="sub">用实时快照对照昨日候选池的计划买区，判断今天该不该动手、动哪只、什么价位。</div>
  <div class="meta">
    <span><b>生成时间</b> {d.get('generated_at','—')}</span>
    <span><b>候选基准日</b> {d.get('base_date','—')}</span>
    <span><b>候选数</b> {len(cards)}</span>
    <span><b>数据源</b> tushare rt_tick 实时快照</span>
  </div>
</header>

<h2>一、先看题材阶段 <span class="en">Stage Gate</span></h2>
<div class="lead">题材阶段是<b>前置闸门</b>：不在启动/发酵期，后面的一切都不用看。</div>
<table>
<thead><tr><th>题材</th><th>阶段</th><th>是否可买</th><th class="num">仓位上限</th></tr></thead>
<tbody>{stage_rows}</tbody></table>

{calendar_note(cal)}

<h2>二、标的操作卡 <span class="en">Action Cards</span></h2>
<div class="lead">
  逐只对照「计划买区」与「今日实时价」。绿色卡片 = 仍在买区、可低吸；
  灰色 = 已远离买区或跌破，不参与。
</div>
<div class="grid g3">
  <div class="card"><div class="k">可低吸</div>
    <div class="v hl-green">{len(buyable)}</div>
    <div class="d">仍在计划买区内</div></div>
  <div class="card"><div class="k">观察/等回踩</div>
    <div class="v hl-amber">{len(watch)}</div>
    <div class="d">高于买区，等回调</div></div>
  <div class="card"><div class="k">放弃</div>
    <div class="v hl-green">{len(drop)}</div>
    <div class="d">已跌破买区，不碰</div></div>
</div>

{cards_html}

<h2>三、今日结论 <span class="en">Takeaway</span></h2>
{takeaway(stages, cards, cal)}

<div class="note hot">
  <span class="t">⚠️ 必须说清楚的限制</span>
  ① 本建议基于<b>昨日的题材阶段</b>（tushare 盘中不提供当日 `daily` / `limit_list_d`），
  阶段本身可能已在今天发生变化，但次日才可确认；<br>
  ② 实时价来自 `rt_tick` 快照，存在约 3 秒延迟，且节前最后一日流动性可能异常；<br>
  ③ <b>这些价位是风险预算，不是价格预测。</b>系统的历史结论是「低吸优于追涨」，
  其含义是统计意义上的，不保证单笔盈利；<br>
  ④ 本报告仅供研究，不构成投资建议，决策与后果由本人承担。
</div>

<footer>
  <span>Quant-Dragon · 龙头战法系统 · 盘中执行</span>
  <span>数据源：tushare Pro VIP rt_tick · 仅供研究，不构成投资建议</span>
</footer>

</div>
</body>
</html>"""

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"live-action-{report_date}.html"
    out.write_text(html, encoding="utf-8")
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", default=None)
    ap.add_argument("--date", default=None)
    a = ap.parse_args()
    p = build(Path(a.live) if a.live else None, a.date)
    print(f"[report] → {p}")
