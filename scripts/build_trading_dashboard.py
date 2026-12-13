#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 P01 方案回测与实盘追踪单页看板。只读本机证据，不联网、不下单、不改策略。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "artifacts/backtests/manifest.json"
OUT = ROOT / "dashboard.html"
LIVE = ROOT / "data/live"
GROUPS = {
    "p01": "P01 与角色单仓",
    "core": "概念角色·日线",
    "theme": "概念角色·盘中",
    "hmq": "回马枪 H01",
    "blog": "博主推荐",
    "discovery": "Codex 自主策略",
    "archive": "历史专题",
}
MODES = {"nav": "收盘净值", "settled": "平仓结算", "event": "事件研究"}


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_profiles():
    doc = read_json(MANIFEST) or {}
    rows = []
    for p in doc.get("profiles") or []:
        m = p.get("metrics") or {}
        rows.append({
            "id": p.get("id"),
            "title": p.get("title"),
            "group": p.get("group"),
            "group_label": GROUPS.get(p.get("group"), p.get("group")),
            "status": p.get("status"),
            "mode": MODES.get(p.get("mode"), p.get("mode")),
            "start": p.get("start"),
            "end": p.get("end"),
            "n": m.get("n"),
            "win": m.get("win"),
            "total": m.get("total"),
            "dd": m.get("dd"),
            "mean": m.get("mean"),
            "files": [x for x in (p.get("files") or []) if isinstance(x, str)],
        })
    return {"through": doc.get("through"), "created": doc.get("created"), "profiles": rows}


def load_live():
    days = []
    for path in sorted(LIVE.glob("daily_*.json")):
        doc = read_json(path)
        if not doc:
            continue
        ctx = doc.get("context") or {}
        plan = ctx.get("entry_plan") or {}
        params = doc.get("params") or {}
        days.append({
            "date": doc.get("as_of") or path.stem.replace("daily_", ""),
            "run_date": doc.get("run_date"),
            "n_candidates": doc.get("n_candidates"),
            "n_recommend": doc.get("n_recommend"),
            "market": doc.get("market"),
            "profile": params.get("rule_profile") or ("p01_net" if params.get("pct_b") == 6.0 else ""),
            "sha256": params.get("sha256") or "",
            "buy_code": plan.get("buy_code"),
            "plan_mode": plan.get("mode"),
            "pick_file": doc.get("pick_file"),
        })
    fills = []
    for line in (LIVE / "v7_fills.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                fills.append(json.loads(line))
            except ValueError:
                pass
    positions = (read_json(LIVE / "v7_positions.json") or {}).get("positions") or []
    return {
        "days": days[::-1],
        "fills": fills[::-1],
        "positions": positions,
        "role": {
            "profile": "p01_peer_12_4_19",
            "sha": "5fd30d26240fba23",
            "waves": 5954,
            "roles": 102875,
            "history": 5285,
            "effective": "20261214",
        },
    }


def main():
    doc = {
        "generated_at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z"),
        "profiles": load_profiles(),
        "live": load_live(),
        "groups": GROUPS,
        "modes": MODES,
    }
    payload = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    html = HTML.replace("@@DATA@@", payload)
    OUT.write_text(html, encoding="utf-8")
    print(OUT, len(html), "bytes", len(doc["profiles"]["profiles"]), "profiles", len(doc["live"]["days"]), "live days")


HTML = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>P01 方案回测与实盘追踪</title>
<style>
:root{--bg:#0d1720;--panel:#132330;--panel2:#172c3a;--line:#294352;--ink:#e8f1f5;--muted:#9bb0bc;--teal:#4fd1b8;--amber:#ffc36b;--red:#ff7b72;--blue:#7cc4ff}
*{box-sizing:border-box}body{margin:0;background:linear-gradient(180deg,#0a1219,#101d27 45%,#0b141b);color:var(--ink);font:14px/1.55 "Segoe UI","Microsoft YaHei",sans-serif}
header{padding:28px 30px 18px;border-bottom:1px solid var(--line);background:rgba(8,18,26,.72)}
h1{margin:0 0 6px;font-size:27px;letter-spacing:.3px}h1 span{color:var(--teal)}.sub{color:var(--muted);max-width:1100px}
.wrap{max-width:1480px;margin:auto;padding:20px 24px 46px}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:16px 0 18px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px}.card b{display:block;font-size:24px;color:var(--teal)}
.card small{color:var(--muted)}.tabs{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0 18px}
.tab{border:1px solid var(--line);background:var(--panel);color:var(--ink);border-radius:999px;padding:8px 16px;cursor:pointer;font-size:14px}
.tab.on{background:var(--teal);color:#07131a;border-color:var(--teal);font-weight:700}.panel{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px;margin-bottom:14px}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:12px}.toolbar input,.toolbar select{background:#0b1821;color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:8px 10px}
.toolbar input{min-width:260px}.hint{color:var(--muted);font-size:12px}.table-wrap{overflow:auto;max-height:640px;border:1px solid var(--line);border-radius:10px}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{padding:8px 10px;border-bottom:1px solid #213a49;text-align:left;white-space:nowrap}
th{position:sticky;top:0;background:#18303e;cursor:pointer;z-index:1}tr:hover td{background:#172b38;cursor:pointer}
td.num{text-align:right;font-variant-numeric:tabular-nums}.up{color:var(--teal)}.down{color:var(--red)}.tag{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:1px 8px;color:var(--muted);font-size:12px}
.detail{display:none}.detail.show{display:block}.kv{display:grid;grid-template-columns:180px 1fr;gap:6px 14px}.kv b{color:var(--muted);font-weight:500}
a{color:var(--blue)}.note{border-left:3px solid var(--amber);background:#1d2b32;padding:10px 14px;border-radius:6px;color:#f2dfbf}
footer{color:var(--muted);font-size:12px;padding:16px 0;border-top:1px solid var(--line)}
@media(max-width:900px){.cards{grid-template-columns:1fr 1fr}.wrap{padding:14px}h1{font-size:22px}}
</style>
</head>
<body>
<header><h1>P01 <span>方案回测与实盘追踪</span></h1>
<div class="sub">本页只读本机证据；不联网、不生成交易计划、不下单。回测是研究档案，实盘以登记成交为准。</div></header>
<main class="wrap">
<div class="cards">
<div class="card"><small>当前线上档案</small><b id="k-profile">-</b><small id="k-sha">-</small></div>
<div class="card"><small>角色历史</small><b id="k-waves">-</b><small>行情段；<span id="k-history">-</span> 段已展示</small></div>
<div class="card"><small>回测方案</small><b id="k-plans">-</b><small>本机 manifest 已收录</small></div>
<div class="card"><small>登记成交</small><b id="k-fills">-</b><small>实盘流水；非纸面</small></div>
</div>
<div class="tabs">
<button class="tab on" data-tab="live">实盘追踪</button>
<button class="tab" data-tab="backtest">方案回测</button>
<button class="tab" data-tab="about">口径与来源</button>
</div>
<section id="tab-live">
<div class="panel">
<div class="toolbar"><b>当前状态</b><span class="hint">旧 p01_net 的历史样本与角色单仓分开看</span></div>
<div class="kv">
<b>线上档案</b><span>p01_peer_12_4_19（指纹 5fd30d26240fba23），2026-12-14 收盘起</span>
<b>首晨</b><span>2026-12-14 09:00 只报切换提示；第一份新计划来自当晚收盘</span>
<b>账户</b><span id="live-account">-</span>
<b>任务</b><span>09:00 push --harness；20:00 run --harness</span>
</div>
</div>
<div class="panel"><div class="toolbar"><b>历史信号快照</b><input id="day-search" placeholder="过滤日期/代码/市场"><span class="hint">按日期倒序；来自 data/live/daily_*.json</span></div>
<div class="table-wrap"><table id="day-table"><thead><tr><th>日期</th><th>档案</th><th>市场</th><th>候选</th><th>推荐</th><th>计划</th><th>指纹</th></tr></thead><tbody></tbody></table></div></div>
<div class="panel"><div class="toolbar"><b>已登记成交</b><span class="hint">实盘流水；缺少记录不等于空仓</span></div>
<div class="table-wrap"><table id="fill-table"><thead><tr><th>时间</th><th>方向</th><th>日期</th><th>代码</th><th>名称</th><th>价格</th><th>股数</th><th>备注</th></tr></thead><tbody></tbody></table></div></div>
<div class="panel"><div class="toolbar"><b>当前持仓</b><span class="hint">来自 data/live/v7_positions.json</span></div><div id="positions" class="hint">-</div></div>
</section>
<section id="tab-backtest" hidden>
<div class="panel"><div class="toolbar"><b>方案回测</b><input id="plan-search" placeholder="搜索方案、状态、编号"><select id="group-filter"></select><select id="status-filter"></select><span class="hint" id="plan-count">-</span></div>
<div class="table-wrap"><table id="plan-table"><thead><tr><th data-sort="title">方案</th><th data-sort="group">方向</th><th data-sort="start">开始</th><th data-sort="end">结束</th><th data-sort="n">平仓</th><th data-sort="win">胜率%</th><th data-sort="total">累计%</th><th data-sort="dd">回撤%</th></tr></thead><tbody></tbody></table></div>
<div class="hint" style="margin-top:8px">点击任一行查看档案、区间和本机证据路径。完整交互回测看板：<a href="artifacts/backtests/dashboard.html">artifacts/backtests/dashboard.html</a></div></div>
<div id="plan-detail" class="panel detail"></div>
</section>
<section id="tab-about" hidden>
<div class="panel"><h3>口径</h3><div class="kv">
<b>回测</b><span>本机 manifest 中的研究快照。不同方案可能有不同成本、日期、仓位和撮合假设，不能直接把累计收益当同一口径。</span>
<b>角色单仓</b><span>1仓、价格联动、5.5%~9.5%、开盘+3%放弃、跟随弱替代普通卖点；96笔、+1,255.99%为2022-01-04至2026-12-04历史回放。</span>
<b>实盘</b><span>只认 data/live/v7_fills.jsonl 登记成交；纸面、回测、模拟记录不能当成交。当前已登记样本只有旧 p01_net 的历史流水。</span>
<b>角色页</b><span>角色库和角色历史已同步到P01飞书工作簿；完整角色历史以本地归档为准。</span>
</div></div>
<div class="panel"><h3>数据来源</h3><div class="kv">
<b>回测</b><span>artifacts/backtests/manifest.json + artifacts/backtests/dashboard.html</span>
<b>信号</b><span>data/live/daily_*.json；历史旧档只作追踪，不代表新策略</span>
<b>成交/持仓</b><span>data/live/v7_fills.jsonl / data/live/v7_positions.json</span>
<b>角色</b><span>data/live/v7/roles/、P01工作簿「角色库」「角色历史」</span>
</div></div>
<div class="note">仅为量化研究参考，不构成投资建议。页面不连接券商、不发送消息、不修改线上参数。</div>
</section>
<footer>生成时间：<span id="generated">-</span> · 本页为静态快照，重新生成：<code>python scripts/build_trading_dashboard.py</code></footer>
</main>
<script>
const DATA = @@DATA@@;
const $ = (id) => document.getElementById(id);
function pct(v){return v===null||v===undefined?'—':Number(v).toFixed(2)}
function cls(v){if(v===null||v===undefined)return '';return Number(v)>=0?'up':'down'}
function esc(v){return String(v??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function tabs(){
  document.querySelectorAll('.tab').forEach(b=>b.onclick=()=>{
    document.querySelectorAll('.tab').forEach(x=>x.classList.toggle('on',x===b));
    ['live','backtest','about'].forEach(n=>$('tab-'+n).hidden = n!==b.dataset.tab);
  });
}
function live(){
  const L=DATA.live,R=L.role;
  $('k-profile').textContent=R.profile; $('k-sha').textContent='sha256 '+R.sha;
  $('k-waves').textContent=R.waves.toLocaleString(); $('k-history').textContent=R.history.toLocaleString();
  $('k-plans').textContent=(DATA.profiles.profiles||[]).length.toLocaleString(); $('k-fills').textContent=L.fills.length;
  $('generated').textContent=DATA.generated_at;
  $('live-account').textContent=L.positions.length?('持仓 '+L.positions.map(x=>x.code).join('、')):'登记持仓 0；以流水与券商回报为准';
  const tb=$('day-table').querySelector('tbody');
  function draw(q=''){
    tb.innerHTML='';L.days.filter(d=>!q||JSON.stringify(d).toLowerCase().includes(q.toLowerCase())).forEach(d=>{
      const tr=document.createElement('tr');
      tr.innerHTML='<td>'+esc(d.date)+'</td><td>'+esc(d.profile||'—')+'</td><td>'+esc(d.market||'—')+'</td><td class="num">'+esc(d.n_candidates??'—')+'</td><td class="num">'+esc(d.n_recommend??'—')+'</td><td>'+esc(d.plan_mode||'—')+' '+esc(d.buy_code||'')+'</td><td>'+esc(d.sha256||'—')+'</td>';
      tb.appendChild(tr);
    });
  }
  draw(); $('day-search').oninput=(e)=>draw(e.target.value);
  const fb=$('fill-table').querySelector('tbody');
  L.fills.forEach(f=>{const tr=document.createElement('tr');tr.innerHTML='<td>'+esc(f.ts)+'</td><td>'+esc(f.side)+'</td><td>'+esc(f.date)+'</td><td>'+esc(f.code)+'</td><td>'+esc(f.name)+'</td><td class="num">'+esc(f.price)+'</td><td class="num">'+esc(f.shares)+'</td><td>'+esc(f.note||f.reason||'')+'</td>';fb.appendChild(tr)});
  $('positions').textContent=L.positions.length?JSON.stringify(L.positions):'空仓（仅据登记持仓视图，不代表券商实际余额）';
}
function backtest(){
  const ps=DATA.profiles.profiles||[];
  const groups=[...new Set(ps.map(p=>p.group))];
  const gs=$('group-filter'); gs.innerHTML='<option value="">全部方向</option>'+groups.map(g=>'<option value="'+esc(g)+'">'+esc(DATA.groups[g]||g)+'</option>').join(''); gs.value='p01';
  const statuses=[...new Set(ps.map(p=>p.status).filter(Boolean))]; const ss=$('status-filter'); ss.innerHTML='<option value="">全部状态</option>'+statuses.map(s=>'<option>'+esc(s)+'</option>').join('');
  let sort='total',desc=true;
  function render(){
    const q=($('plan-search').value||'').toLowerCase(),g=gs.value,s=ss.value;
    let rows=ps.filter(p=>(!g||p.group===g)&&(!s||p.status===s)&&(!q||JSON.stringify(p).toLowerCase().includes(q)));
    rows.sort((a,b)=>{let x=a[sort]??'',y=b[sort]??'';if(typeof x==='number'&&typeof y==='number')return desc?y-x:x-y;return desc?String(y).localeCompare(String(x)):String(x).localeCompare(String(y))});
    $('plan-count').textContent=rows.length+' / '+ps.length+' 个方案';
    const tb=$('plan-table').querySelector('tbody');tb.innerHTML='';
    rows.forEach(p=>{const tr=document.createElement('tr');tr.innerHTML='<td>'+esc(p.title)+'</td><td>'+esc(p.group_label||p.group)+'</td><td>'+esc(p.start)+'</td><td>'+esc(p.end)+'</td><td class="num">'+esc(p.n??'—')+'</td><td class="num">'+pct(p.win)+'</td><td class="num '+cls(p.total)+'">'+pct(p.total)+'</td><td class="num">'+pct(p.dd)+'</td>';tr.onclick=()=>detail(p);tb.appendChild(tr)});
  }
  function detail(p){const box=$('plan-detail');box.classList.add('show');box.innerHTML='<div class="toolbar"><b>'+esc(p.title)+'</b><span class="tag">'+esc(p.status||'')+'</span></div><div class="kv"><b>编号</b><span>'+esc(p.id)+'</span><b>区间</b><span>'+esc(p.start)+' ~ '+esc(p.end)+'</span><b>模式</b><span>'+esc(p.mode)+'</span><b>平仓</b><span>'+esc(p.n)+'</span><b>胜率/累计/回撤</b><span>'+pct(p.win)+'% / '+pct(p.total)+'% / '+pct(p.dd)+'%</span><b>证据</b><span>'+(p.files||[]).slice(0,8).map(f=>esc(f)).join('<br>')+'</span></div>';}
  document.querySelectorAll('#plan-table th').forEach(th=>th.onclick=()=>{const k=th.dataset.sort;if(!k)return;if(sort===k)desc=!desc;else{sort=k;desc=true}render()});
  ['plan-search','group-filter','status-filter'].forEach(id=>$(id).oninput=$(id).onchange=render);render();
}
tabs();live();backtest();
</script>
</body>
</html>'''

if __name__ == "__main__":
    main()
