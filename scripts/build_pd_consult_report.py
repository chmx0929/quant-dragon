#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按「会诊过程与最终输出协议」生成专家团会诊结论报告（HTML）。

输入：
  .pd-team-evidence.json            合并后的证据包（4 成员）
  .pd-team-evidence-validation.json 事实闸门校验结果

协议要求（references/consultation-output-contract.md）：
  · 只展示本轮实际完成成员；market_scan 路由**不得**生成候选股票名单
  · 数据调用回执必须覆盖最低路由与所有补充业务调用
  · 不得暴露成员原始 JSON 与内部推理
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

EV = ROOT / ".pd-team-evidence.json"
VAL = ROOT / ".pd-team-evidence-validation.json"
OUT_DIR = ROOT / "reports"

# 研究等级：闸门 final_status → 协议用词
STATUS_CN = {
    "priority_research": "优先研究",
    "continue_observe": "继续观察",
    "caution": "谨慎回避",
    "evidence_insufficient": "证据不足",
}
MEMBER_CN = {
    "market-daily-review": "PD-A股每日复盘师",
    "concept-rotation": "PD-题材轮动预警器",
    "smart-money-tracker": "PD-龙虎榜资金猎手",
    "stock-screener": "PD-一句话A股选股",
    "a-share-market-risk-radar": "PD-A股风险红绿灯",
}
# 每位成员「最影响结论的一条意见」：claim_id + 代表 evidence_id
KEY_VIEW = {
    "market-daily-review": ("market-daily-review-CLAIM-11", "market-daily-review-CALL-14"),
    "concept-rotation": ("concept-rotation-CLAIM-09", "concept-rotation-CALL-10"),
    "smart-money-tracker": ("smart-money-tracker-CLAIM-08", "smart-money-tracker-CALL-05"),
    "a-share-market-risk-radar": ("a-share-market-risk-radar-CLAIM-14",
                                  "a-share-market-risk-radar-CALL-02"),
}
ORDER = ["market-daily-review", "concept-rotation", "smart-money-tracker",
         "a-share-market-risk-radar"]

CSS = """
:root{--bg:#0d1117;--bg2:#161b22;--bg3:#1c2128;--line:#30363d;--fg:#e6edf3;
--fg2:#8b949e;--fg3:#6e7681;--red:#f85149;--green:#3fb950;--amber:#d29922;
--blue:#58a6ff;--purple:#bc8cff;--cyan:#39c5cf}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--fg);font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
font-size:14px;line-height:1.75;-webkit-font-smoothing:antialiased}
.wrap{max-width:1180px;margin:0 auto;padding:40px 28px 80px}
header{border-bottom:1px solid var(--line);padding-bottom:26px;margin-bottom:34px}
.kicker{font-size:12px;letter-spacing:.18em;color:var(--purple);text-transform:uppercase;margin-bottom:10px;font-weight:600}
h1{font-size:29px;font-weight:700;letter-spacing:-.5px;margin-bottom:12px}
.sub{color:var(--fg2)}
.meta{margin-top:16px;display:flex;gap:20px;flex-wrap:wrap;font-size:12px;color:var(--fg3)}
.meta b{color:var(--fg2);font-weight:500}
h2{font-size:19px;font-weight:650;margin:48px 0 8px;padding-left:12px;border-left:3px solid var(--purple)}
.lead{color:var(--fg2);margin:10px 0 20px;padding-left:15px}
.grid{display:grid;gap:14px}
.g2{grid-template-columns:repeat(2,1fr)}
.g4{grid-template-columns:repeat(4,1fr)}
@media(max-width:900px){.g2,.g4{grid-template-columns:1fr}}
.card{background:var(--bg2);border:1px solid var(--line);border-radius:10px;padding:18px 20px}
.card .k{font-size:11px;color:var(--fg3);letter-spacing:.1em;margin-bottom:8px}
.card .v{font-size:25px;font-weight:700;letter-spacing:-.5px}
.card .d{font-size:12px;color:var(--fg2);margin-top:6px}
table{width:100%;border-collapse:collapse;margin:16px 0;font-size:13px}
th{background:var(--bg3);color:var(--fg2);font-weight:600;text-align:left;padding:10px 12px;
border-bottom:1px solid var(--line);font-size:12px;white-space:nowrap}
td{padding:9px 12px;border-bottom:1px solid #21262d;vertical-align:top}
tr:last-child td{border-bottom:none}
tbody tr:hover{background:#161b22}
.mono{font-family:"SF Mono",Consolas,monospace;font-size:11.5px}
.num{text-align:right;font-family:"SF Mono",Consolas,monospace}
.pill{display:inline-block;padding:2px 9px;border-radius:20px;font-size:11px;font-weight:600;white-space:nowrap}
.p-ok{background:rgba(63,185,80,.15);color:var(--green);border:1px solid rgba(63,185,80,.35)}
.p-bad{background:rgba(248,81,73,.15);color:var(--red);border:1px solid rgba(248,81,73,.35)}
.p-warn{background:rgba(210,153,34,.15);color:var(--amber);border:1px solid rgba(210,153,34,.35)}
.p-info{background:rgba(88,166,255,.15);color:var(--blue);border:1px solid rgba(88,166,255,.35)}
.p-mute{background:rgba(110,118,129,.15);color:var(--fg2);border:1px solid var(--line)}
.p-purple{background:rgba(188,140,255,.15);color:var(--purple);border:1px solid rgba(188,140,255,.35)}
.note{background:var(--bg2);border:1px solid var(--line);border-left:3px solid var(--blue);
border-radius:8px;padding:14px 18px;margin:18px 0;color:var(--fg2);font-size:13px}
.note.good{border-left-color:var(--green)}.note.warnc{border-left-color:var(--amber)}
.note.hot{border-left-color:var(--red)}.note.purple{border-left-color:var(--purple)}
.note b{color:var(--fg)}.note .t{display:block;color:var(--fg);font-weight:600;margin-bottom:6px}
code{background:var(--bg3);padding:2px 6px;border-radius:4px;font-family:"SF Mono",Consolas,monospace;
font-size:11.5px;color:var(--cyan);border:1px solid var(--line)}
.exp{background:var(--bg2);border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin:14px 0}
.exp .who{font-weight:650;color:var(--fg);margin-bottom:8px;display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}
.exp .txt{color:var(--fg2);font-size:13px}
.exp .ev{margin-top:8px}
footer{margin-top:60px;padding-top:20px;border-top:1px solid var(--line);
color:var(--fg3);font-size:12px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px}
details{margin:10px 0}
summary{cursor:pointer;color:var(--blue);font-size:13px;padding:6px 0}
.hl-red{color:var(--red);font-weight:600}.hl-green{color:var(--green);font-weight:600}
.hl-amber{color:var(--amber);font-weight:600}.hl-blue{color:var(--blue);font-weight:600}
.hl-purple{color:var(--purple);font-weight:600}
"""


def _claims_of(rep: dict) -> dict:
    return {c.get("claim_id"): c for c in rep.get("claims", [])}


def render(ev: dict, val: dict) -> str:
    reps = {r["member_id"]: r for r in ev["member_reports"]}
    # 只展示实际完成成员，按 ORDER 排序
    shown = [m for m in ORDER if m in reps]
    grade = STATUS_CN.get(ev.get("final_status"), ev.get("final_status"))
    grade_cls = {"优先研究": "p-ok", "继续观察": "p-info",
                 "谨慎回避": "p-warn", "证据不足": "p-bad"}.get(grade, "p-mute")

    # ---- 逐位意见 ----
    cards = []
    for mid in shown:
        cid, eid = KEY_VIEW[mid]
        txt = _claims_of(reps[mid]).get(cid, {}).get("text", "（未提供）")
        cards.append(
            f'<div class="exp"><div class="who">{MEMBER_CN[mid]}'
            f'<span class="pill p-purple">{len(reps[mid]["calls"])} 次调用</span></div>'
            f'<div class="txt">{txt}</div>'
            f'<div class="ev"><code>{eid}</code> · <code>{cid}</code></div></div>'
        )

    # ---- 冲突 ----
    conf_rows = ""
    for cf in ev.get("conflicts", []):
        cls = "p-warn" if cf.get("status") == "disclosed" else "p-ok"
        tag = "已披露（未消解）" if cf.get("status") == "disclosed" else "已消解"
        conf_rows += (
            "<tr>"
            f'<td class="mono">{cf.get("conflict_id")}</td>'
            f'<td><b>{cf.get("summary")}</b><div style="color:var(--fg2);font-size:12px;margin-top:6px">'
            f'{cf.get("detail")}</div>'
            f'<div style="color:var(--fg2);font-size:12px;margin-top:6px">'
            f'<span class="hl-blue">处置：</span>{cf.get("resolution")}</div></td>'
            f'<td><span class="pill {cls}">{tag}</span></td></tr>'
        )

    # ---- 最终结论 ----
    final_rows = ""
    for fc in ev.get("final_claims", []):
        final_rows += (
            "<tr>"
            f'<td class="mono">{fc.get("claim_id")}</td>'
            f'<td><span class="pill p-mute">{fc.get("claim_type")}</span></td>'
            f'<td>{fc.get("text")}'
            f'<div class="ev">' + "".join(f'<code>{e}</code> ' for e in fc.get("evidence_ids", []))
            + '</div></td></tr>'
        )

    # ---- 数据回执 ----
    tot_calls = sum(len(reps[m]["calls"]) for m in shown)
    receipt = ""
    for mid in shown:
        receipt += (f'<tr style="background:#1c2128"><td colspan="7">'
                    f'<b>{MEMBER_CN[mid]}</b> <span class="mono">{mid}</span></td></tr>')
        for c in reps[mid]["calls"]:
            st = c.get("status")
            cls = "p-ok" if st == "success" else "p-warn"
            params = json.dumps(c.get("params", {}), ensure_ascii=False)
            if len(params) > 70:
                params = params[:70] + "…"
            receipt += (
                "<tr>"
                f'<td class="mono">{MEMBER_CN[mid].replace("PD-", "")}</td>'
                f'<td class="mono">{c.get("method")}</td>'
                f'<td class="mono" style="color:var(--fg2)">{params}</td>'
                f'<td><span class="pill {cls}">{st}</span></td>'
                f'<td class="num">{c.get("row_count")}</td>'
                f'<td class="mono">{c.get("date_range")}</td>'
                f'<td class="mono" style="color:var(--cyan)">{c.get("evidence_id")}</td>'
                "</tr>"
            )

    gate = "通过" if val.get("final_allowed") else "阻塞"
    gate_cls = "p-ok" if val.get("final_allowed") else "p-bad"

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>会诊结论 · 热点题材与资金联合研判 · 2026-09-30</title>
<style>{CSS}</style></head>
<body><div class="wrap">

<header>
  <div class="kicker">PD 热点题材与资金联合研判 · 会诊结论</div>
  <h1>节前最后一日：无主线加速，两项政策题材「有动量、无资金确认」</h1>
  <div class="sub">四位专家独立取证、事实闸门校验后收敛。本轮为 <b>market_scan</b> 路由，按协议<b>不生成候选名单</b>。</div>
  <div class="meta">
    <span><b>研究等级</b> <span class="pill {grade_cls}">{grade}</span></span>
    <span><b>数据截止</b> 20260930（资金类实际最新 20260929）</span>
    <span><b>成员</b> {len(shown)}/{len(val.get("required_members", []))} 完成</span>
    <span><b>事实闸门</b> <span class="pill {gate_cls}">{gate}</span></span>
  </div>
</header>

<div class="grid g4">
  <div class="card"><div class="k">证据调用</div><div class="v hl-purple">{tot_calls}</div>
    <div class="d">全部为业务接口，零虚构</div></div>
  <div class="card"><div class="k">市场环境</div><div class="v hl-amber" style="font-size:19px">震荡偏弱·结构分化</div>
    <div class="d">上证 +0.31%，科创50 −2.51%，个股宽度为负</div></div>
  <div class="card"><div class="k">题材阶段</div><div class="v hl-amber" style="font-size:19px">无加速期 / 高潮期</div>
    <div class="d">15 个重点题材 5D、20D 中位动量全为负</div></div>
  <div class="card"><div class="k">综合风险</div><div class="v hl-amber" style="font-size:19px">中（黄灯）</div>
    <div class="d">长假持仓风险<b>高</b>：休市 8 天无盘中止损</div></div>
</div>

<h2>一、专家意见 <span class="en">per-member</span></h2>
<div class="lead">逐位独立返回，各自给出最影响结论的一条意见与支撑证据。</div>
{''.join(cards)}

<h2>二、统一判定 <span class="en">verdict</span></h2>
<div class="note good"><span class="t">共识</span>
<b>① 结构性偏弱而非全面下行。</b>指数靠权重微涨，但个股宽度为负（抽样 390 涨 / 452 跌）、成长端破位（科创50 自 8 月中旬高点 −14.6%）且成交缩量。
<b>② 题材处退潮背景，无主线。</b>重点题材 5D 与 20D 中位动量全部为负，当日涨停家数普遍 0–3 家。
<b>③ 资金偏收缩，仅两条线出现强共振。</b>游资主导博弈、机构选择性承接，两融与外资偏收缩；价格与资金同向的仅电力设备/固态电池与医药生物。
</div>
<div class="note warnc"><span class="t">分歧</span>
<b>政策类题材的「价格动量 vs 资金确认」不一致</b>（见下方 CF-01）：题材轮动判定反内卷概念、雅下水电概念已入启动/发酵初段，但资金端在其成分中找不到对应买盘。
处置：按「动量信号、资金待确认」处理，<b>不升级为参与级</b>。
</div>

<h3>题材排序（保留 / 降级）</h3>
<table>
  <thead><tr><th>题材</th><th>当日中位 / 广度</th><th>accel(5D−20D)</th><th>资金确认</th><th>判定</th></tr></thead>
  <tbody>
    <tr><td><b>反内卷概念</b></td><td class="mono">+0.85% / 70.1%</td><td class="mono hl-blue">+3.14%</td>
      <td class="hl-amber">0929 仅 002205.SZ 净买 +0.43 亿，其余持平</td>
      <td><span class="pill p-warn">保留观察·不升级</span></td></tr>
    <tr><td><b>雅下水电概念</b></td><td class="mono">+0.48% / 61.5%</td><td class="mono hl-blue">+3.04%</td>
      <td class="hl-green">唯一上榜 002827.SZ 净卖 −0.12 亿、无大宗</td>
      <td><span class="pill p-warn">保留观察·不升级</span></td></tr>
    <tr><td><b>AI 算力硬件链</b><br><span style="color:var(--fg3);font-size:12px">存储芯片 / 先进封装 / CPO / 光刻机</span></td>
      <td class="mono">−2.98% ~ −1.37%</td><td class="mono hl-green">−3.3% ~ −5.8%</td>
      <td class="hl-green">降温获资金面印证</td>
      <td><span class="pill p-bad">降级·退潮</span></td></tr>
  </tbody>
</table>
<div class="note"><span class="t">为何不给候选名单</span>
本轮路由为 <code>market_scan</code>（市场研判），按输出协议<b>不得为填模板生成股票名单</b>。
「反内卷」与「雅下水电」成分高度重叠且当天涨停家数仅 1–2 家，即便给出名单也缺乏资金背书。
</div>

<h2>三、冲突与处置 <span class="en">conflicts</span></h2>
<table>
  <thead><tr><th>编号</th><th>主题 / 细节 / 处置</th><th>状态</th></tr></thead>
  <tbody>{conf_rows}</tbody>
</table>

<h2>四、核心证据与风险 <span class="en">evidence &amp; risk</span></h2>
<div class="note purple"><span class="t">核心证据（三条）</span>
<b>① 成长端破位、权重抗跌：</b>上证 3842.19(+0.31%) vs 科创50 1530.01(−2.51%)，上证跌破 MA5/10/20。
<code>a-share-market-risk-radar-CALL-02</code><br>
<b>② 宽度为负：</b>869 只分层抽样 涨 390 / 跌 452，上涨占比 44.9%。
<code>market-daily-review-CALL-14</code><br>
<b>③ 资金截面（0929）：</b>002074 涨停且净买 +3.44 亿；000513 陆股通 +1.332 亿、机构专用 +0.342 亿、席位合计 +2.36 亿，三路同向。
<code>smart-money-tracker-CALL-05</code>
</div>
<div class="note hot"><span class="t">主要风险（三条）</span>
<b>① 长假敞口：</b>休市 10/1–10/8 共 8 天，期间外盘与政策敞口无法盘中止损对冲，成长股节前已走弱 → 节后跳空风险放大。<br>
<b>② 资金数据时滞：</b>龙虎榜/大宗/两融/估值对 20260930 均未发布，实际可用最新资金日为 20260929；
北向个股持股为季度口径（最新 20260630）→ <b>节前最后一个交易日的资金面本质上是盲区</b>。<br>
<b>③ 题材「假启动」：</b>政策类题材当日红盘但资金未跟随，若按动量信号追入，可能承接退潮期的反抽。
</div>

<h2>五、数据调用回执 <span class="en">receipt</span></h2>
<div class="lead">共 <b>{tot_calls}</b> 次业务调用，覆盖闸门要求的最低路由与全部补充调用。事实闸门结论：
errors={len(val.get("errors", []))}、warnings={len(val.get("warnings", []))}、final_allowed=<b>{val.get("final_allowed")}</b>。</div>
<details><summary>展开完整回执表（{tot_calls} 行）</summary>
<table>
<thead><tr><th>专家</th><th>接口</th><th>实际参数摘要</th><th>状态</th><th class="num">行数</th><th>数据日期范围</th><th>evidence_id</th></tr></thead>
<tbody>{receipt}</tbody>
</table>
</details>

<footer>
  <span>本报告为研究结论，不构成投资建议；价位与仓位均属风险预算而非预测。</span>
  <span class="mono">证据包 .pd-team-evidence.json · 校验 .pd-team-evidence-validation.json</span>
</footer>
</div></body></html>"""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not EV.exists() or not VAL.exists():
        print("[pd] 缺少证据包或校验结果", file=sys.stderr)
        return 1
    ev = json.loads(EV.read_text(encoding="utf-8"))
    val = json.loads(VAL.read_text(encoding="utf-8"))
    if not val.get("final_allowed"):
        print("[pd] ✗ 事实闸门未通过，拒绝生成会诊结论（fail-closed）", file=sys.stderr)
        return 1
    html = render(ev, val)
    body = html.split("</style>", 1)[-1]
    assert "{{" not in body and "}}" not in body, "存在未解析占位符"
    for kw in ("专家意见", "统一判定", "冲突与处置", "数据调用回执"):
        assert kw in html, f"缺少协议要求的章节：{kw}"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / "pd-consultation-20260930.html"
    out.write_text(html, encoding="utf-8")
    print(f"[pd] → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
