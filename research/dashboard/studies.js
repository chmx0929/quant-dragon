let current=null;
const position = (dates,key)=>{let a=0,b=dates.length;while(a<b){const m=(a+b)>>1;if(dates[m]<key)a=m+1;else b=m;}return a;};
const sessionDays=(a,b)=>indexDays.slice(position(indexDays,a),position(indexDays,b+"~"));
const spanWin = v=>v.length?v.filter(x=>x>0).length/v.length*100:null;
const shortTitle = p=>p.tag?DB.labels.tags[p.tag]+" · "+DB.labels.sources[p.source]:p.title;

function timeline(dates,nav,days){
  const i=position(dates,days[0]);
  const seed=i?nav[i-1]:1;
  let j=i,last=1,peak=1,worst=0;
  const total=[],dd=[],values=[];
  for(const d of days){
    while(j<dates.length&&dates[j]<=d)last=nav[j++]/seed;
    peak=Math.max(peak,last);
    const drop=100*(1-last/peak);
    worst=Math.max(worst,drop);
    values.push(last);total.push(100*(last-1));dd.push(-drop);
  }
  return {total,dd,values,worst,seed};
}
function clipped(t){
  const r=t.slice();r[3]="";r[4]=null;r[7]="期内未结";r[9]=null;r[10]="";r[11]=null;r[13]="";return r;
}
function summarize({p,t},a,b,useSettled=false){
  const whole=a===p.start&&b===p.end, isEvent=p.mode==="event";
  const mode=useSettled&&t.realized?"settled":p.mode;
  const rows=[];
  if(!p.aggregate){
    for(const item of t.rows){
      const ent=item[2],out=item[3];
      if(ent>b)continue;
      if(isEvent){
        if(ent>=a)rows.push(S.asof&&(out>b||(!out&&b<p.end))?clipped(item):item);
      }else if(!out||out>=a){
        rows.push(out>b||(!out&&!whole&&b<p.end)?clipped(item):item);
      }
    }
  }
  const done=rows.filter(t=>t[3]),returns=done.map(t=>t[4]);
  const grouped=new Map();
  for(const t of done){
    if(!grouped.has(t[2]))grouped.set(t[2],[]);
    grouped.get(t[2]).push(t[4]);
  }
  const daily=Array.from(grouped.values(),mean);
  const days=sessionDays(a,b);
  const line=isEvent?null:timeline(t.dates,useSettled&&t.realized?t.realized:t.nav,days);
  const original=p.aggregate&&whole?p.metrics:{};
  return {p,t,mode,whole,a,b,days,rows,done,returns,grouped,daily,line,
    total:line?.total.at(-1)??null,dd:line?.worst??null,
    n:p.aggregate?original.n??null:returns.length, win:p.aggregate?original.win??null:spanWin(returns),
    avg:p.aggregate?original.mean??null:mean(returns),mid:median(returns),wins:p.aggregate?null:returns.filter(x=>x>0).length,
    open:p.aggregate?null:rows.length-done.length,dayMean:mean(daily),
    without:daily.length>1?mean(daily.slice().sort((a,b)=>a-b).slice(0,-1)):null,
  };
}
function formContext(all){
  const compare=S.page==="compare", event=all[0].p.mode==="event";
  const a=all.map(x=>x.p.start).sort().at(-1),b=all.map(x=>x.p.end).sort()[0];
  if(a>b||!sessionDays(a,b).length)return {all,compare,event,a,b,empty:true};
  const sessions=sessionDays(a,b);
  let from=S.from&&S.from>=a?S.from:a,to=S.to&&S.to<=b?S.to:b;
  if(!sessionDays(from,to).length){from=a;to=b;S.from=S.to="";}
  const dates=sessionDays(from,to),years=uniq(sessions.map(d=>d.slice(0,4)));
  const summarized=all.map(x=>summarize(x,from,to,!compare&&S.settled));
  return {all,a,b,from,to,sessions,dates,years,summarized,main:summarized[0],compare,event};
}
function holdingLabel(p){return p.unit==="日组合"?"已结组合日":p.mode==="event"?"已结事件":"已平仓";}
function kpis(m){
  const event=m.mode==="event",unit=m.p.unit==="日组合", unavailable=m.p.aggregate&&!m.whole;
  const nText=finite(m.n)?fmt(m.n):"—";
  const help=m.p.aggregate?(unavailable?"缺分段逐笔":"原表全程数据"):finite(m.wins)?fmt(m.wins)+" / "+nText+" 盈利":"原表口径";
  const count=[holdingLabel(m.p),nText+(finite(m.n)?(unit?" 日":" 笔"):""),m.open==null?"未提供逐笔":(event&&!S.asof?"原档未结 ":"期末未结 ")+fmt(m.open)+(unit?" 日":" 笔")];
  const cards=event?[
    ["事件笔均",pc(m.avg,true,3),"已结事件等权",m.avg],
    ["事件胜率",pc(m.win,false),help],
    ["入场日均值",pc(m.dayMean,true,3),fmt(m.daily.length)+" 个有已结事件的日期",m.dayMean],
    ["去最佳日均值",pc(m.without,true,3),"剔除最强的一个入场日",m.without],count,
  ]:[
    ["累计收益率",pc(m.total),m.line?"期末相对净值 "+fmt(m.line.values.at(-1),4):"",m.total],
    [unit?"组合日胜率":"平仓胜率",pc(m.win,false),help],
    ["最大回撤",pc(m.dd,false),m.mode==="settled"?"平仓点回撤":"按收盘净值计算"],
    [unit?"组合日均值":"笔均收益",pc(m.avg),m.p.aggregate?"原档全期统计":"中位数 "+pc(m.mid),m.avg],count
  ];
  return `<div class="kpis">${cards.map(([l,v,d,num],i)=>`<div class="card kpi"><div class="k-label">${l}</div><strong class="num ${color(num)}">${v}</strong><small>${d}</small></div>`).join("")}</div>`;
}
function rulesCard(p){
  return `<aside class="card rules"><div class="top"><h2>回测条件</h2>${btn("files",icon("book",15)+" 查看来源",p.id,"text")}</div>
    <dl>${Object.entries(p.rules).map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
    <div class="explain ${p.archive||p.status==="事后筛选"?"risk":""}">${icon("info",16)}<span>${esc(p.note)}</span></div>
    <div class="top tail">${btn("grid-open","相关参数表 "+icon("arrow",14),p.related?p.related:p.tag?"qualified":p.group==="archive"?(p.family==="QuantBox"?"quantbox":p.id.startsWith("grid-")?"legacy-grid":"v7-archive"):starts[p.group],"text")}
    ${p.tag?link("artifacts/subjective/roles_20261213/dashboard.html","原版看板"):btn("lib-open","方向索引",p.group,"text")}</div>
  </aside>`;
}
function profileSelect(p){
  const peers=profiles.filter(x=>x.group===p.group);
  if(p.group==="core"){
    let a=Object.entries(DB.labels.tags).map(([k,l])=>[k,l]);
    a.push(...peers.filter(x=>!x.tag).map(x=>[x.id,x.title]));
    return select("choose-core",a,p.tag||p.id,"核心方案或其他主观试验")+
       (p.tag?select("choose-source",Object.entries(DB.labels.sources),p.source,"行业来源")+
        select("choose-period",Object.entries(DB.labels.periods),p.period,"独立回放窗口"):"");
  }
  let family=uniq(peers.map(x=>x.family)),options=peers;
  if(p.group==="archive"){
    options=peers.filter(x=>x.family===p.family);
    return select("choose-family",family.map(x=>[x,x]),p.family,"历史专题")+
      select("choose-strategy",options.map(x=>[x.id,x.title]),p.id,"历史方案","profile-select");
  }
  return `<select id="choose-strategy" class="profile-select" aria-label="回测方案">${family.map(f=>`<optgroup label="${esc(f)}">${opts(options.filter(x=>x.family===f).map(x=>[x.id,x.title]),p.id)}</optgroup>`).join("")}</select>`;
}
function intro(p){
  const title=p.tag?"核心票库 · "+p.strategy:p.title;
  const curve=S.settled&&p.hasRealized?"settled":p.mode;
  return groupNav(p.group)+`<div class="top intro">
   <div class="headline"><div class="row"><h1>${esc(title)}</h1>${badge(p.status)}</div>
    <div class="meta"><span>${esc(cashLabel[curve])}</span><i></i><span>${esc(p.cost)}</span><i></i><span>${rangeLabel(p.start,p.end)}</span></div></div>
   <div class="row selectors">${profileSelect(p)}
    ${btn("start-compare",icon("compare")+" 方案对比",p.id,"primary")}
   </div></div>`;
}
function timeControls(){
  const {a,b,from,to,years,sessions}=current;
  const spans=[["all","全期"],...years.map(y=>[y,y]),["47","近 47 日"]];
  return `<div class="range top">
    <div class="seg range-seg">${spans.map(([k,label])=>{
      const v=limits(k);return btn("period",label,k,active(v[0]===from&&v[1]===to&&(k==="all"||from!==a||to!==b)));
    }).join("")}</div>
    <div class="row dates"><input aria-label="起始日期" id="from" type="date" min="${date(a)}" max="${date(b)}" value="${date(from)}"><span>至</span><input aria-label="结束日期" id="to" type="date" min="${date(a)}" max="${date(b)}" value="${date(to)}">
    ${btn("period",icon("reset",15),"all","bare","aria-label='恢复全期' title='恢复全期'")}</div>
  </div>`;
}
function limits(key){
  const {a,b,sessions}=current;
  if(key==="47")return [sessions[Math.max(sessions.length-47,0)],b];
  if(key==="all")return [a,b];
  const days=sessions.filter(d=>d.startsWith(key));
  return [days[0],days.at(-1)];
}
function setPeriod(from,to){
  if(!from||!to||from<current.a||to>current.b||from>to||!sessionDays(from,to).length){
    toast("请在原回测窗口内选取至少一个交易日");$("#from").value=date(current.from);$("#to").value=date(current.to);return;
  }
  S.from=from;S.to=to;S.tpage=0;paint();
}

const COMPS={
  ...(byId.has("lab-lower-peer-550-19-full")?{
    roles:["P01 买卖联动",["p01-standard","lab-lower-peer-550-0-full","lab-lower-peer-550-8-full","lab-lower-peer-550-19-full","lab-linked-peer-3-100-flat-0-0-full"]],
    rolereview:["2026 空仓重启",["standard-peer-0-0-0","lower-peer-550-0","lower-peer-550-8","lower-peer-550-19","linked-peer-3-100-flat-0-0"].map(k=>"lab-"+k+"-reset-review")],
    roleshort:["47 日空仓重启",["standard-peer-0-0-0","lower-peer-550-0","lower-peer-550-8","lower-peer-550-19","linked-peer-3-100-flat-0-0"].map(k=>"lab-"+k+"-reset-short")],
    rolefilters:["替换候选门",["p01-standard","lab-lower-peer-550-19-full","lab-linked-peer-1-100-open-full","lab-unclassified-peer-550-300-profile-p01-weak-full","lab-safety-peer-full"]],
    roleoriginal:["保留 P01 价格条件",["p01-standard","lab-orig-peer-0-4-0-full","lab-orig-peer-0-4-8-full","lab-orig-peer-0-4-39-full","lab-orig-peer-0-4-19-full"]],
    roleextra:["5.5% 追加角色",["lab-lower-peer-550-19-full","lab-cond-peer-0-4-19-1-full","lab-cond-peer-12-0-19-1-full","lab-cond-peer-12-4-19-1-full","lab-cond-peer-12-4-19-3-full"]],
    roletriple:["三仓追加角色",["lab-linked-peer-3-100-flat-0-0-full","lab-cond-peer-0-4-19-3-full","lab-cond-peer-12-0-19-3-full","lab-cond-peer-12-4-19-3-full","lab-cond-theme-12-4-19-3-full"]],
    roleslots:["单仓与分仓",["lab-lower-peer-550-19-full","lab-linked-peer-1-60-flat-0-0-full","lab-linked-peer-2-100-flat-0-0-full","lab-linked-peer-3-100-flat-0-0-full","lab-p01-peer-3-100-flat-0-0-full"]]
  }:{}),
  mix:["跨方向",["p01-standard","hmq-base","core-friday-sw-long","d02-verify-breadth-10"]],
  pair:["P01 与核心票",["p01-standard","core-friday-sw-long","core-friday-fine-long"]],
  p01:["P01 撮合",["p01-standard","p01-rotation","p01-standard_cash","p01-standard_cash_double_slip"]],
  hmq:["回马枪",["hmq-base","hmq-moderate","hmq-open-moderate","hmq-rise-moderate"]],
  hmqcost:["H01 费用",["hmq-base","hmq-base-gross","hmq-base-double_slippage","hmq-base-drop_best_three"]],
  core:["核心票库",["core-friday-sw-long","core-frozen-sw-long","core-wave-sw-long","core-annual-sw-long"]],
  d:["自主策略",["d01-verify-repair-1","d02-verify-breadth-10","d02-verify-double_slippage"]],
  theme:["主题事件",["theme-correlation-touch","theme-correlation-confirm","theme-correlation-floor","theme-correlation-above"]],
  blog:["微博事件",["weibo-open","weibo-low","weibo-wait","weibo-confirm","weibo-fresh"]]
};
function addComparison(id,reset=false){
  const p=byId.get(id),kind=p.mode==="event"?"event":"account";
  if(reset){
    S.compareKind=kind;
    S.choice=[id];
    let ids=p.group==="discovery"?COMPS.d[1]:COMPS[p.group]?.[1]||[];
    if(p.roleLab){
      ids=COMPS[{"reset-review":"rolereview","reset-short":"roleshort",full:"roles"}[p.roleWindow]][1];
    }else if(p.tag){
      const other=p.source==="sw"?"fine":"sw";
      ids=[`core-${p.tag}-${other}-${p.period}`,"p01-standard"];
    }else if(p.group==="hmq"&&p.id.startsWith("hmq-base-")){
      ids=COMPS.hmqcost[1];
    }else if(p.id.startsWith("multirole-")){
      const src=p.id.split("-")[1];
      ids=["multirole","theme"].flatMap(a=>["touch","confirm"].map(k=>a+"-"+src+"-"+k));
    }else if(p.group==="theme"){
      const src=p.id.split("-")[1];
      ids=["touch","confirm","floor","above"].map(k=>`theme-${src}-${k}`);
    }else if(p.id.startsWith("zh-")){
      ids=[];
    }else if(p.id.startsWith("bili-")){
      ids=profiles.filter(t=>t.id.startsWith("bili-")&&t.mode===p.mode&&!t.archive).map(t=>t.id);
    }
    for(const other of ids){
      if(other!==id&&S.choice.length<4&&byId.get(other)?.mode===p.mode&&byId.get(other).start<=p.end&&byId.get(other).end>=p.start)S.choice.push(other);
    }
    if(S.choice.length===1&&kind==="account"&&id!==presets.p01&&p.start<=byId.get(presets.p01).end&&p.end>=byId.get(presets.p01).start)S.choice.push(presets.p01);
    cleanRange();navigate("compare");return;
  }
  if(S.choice.includes(id))return toast("已在对比中");
  if(S.choice.length>=5)return toast("最多同时比较 5 个视图");
  if(kind!==S.compareKind)return toast("账户和事件请分开比较");
  S.choice.push(id);dismiss();cleanRange();paint();
}
function comparisonIntro(){
  const {all,event}=current;
  const selected=all.map(x=>x.p);
  const used=selected.map(p=>p.id).join(",");
  return `<div class="top compare-head"><div><h1>方案对比</h1><p class="muted">最多 5 个视图 · 自动取共同日期 · 账户与事件分开</p></div>
    <div class="row"><div class="seg">${btn("compare-preset","账户","mix",active(!event))}${btn("compare-preset","事件","theme",active(event))}</div>
    ${btn("compare-search",icon("plus")+" 加入对比","","primary",all.length>=5?"disabled":"")}</div></div>
    <div class="row presets"><small>常用对照</small>${Object.entries(COMPS).map(([k,[name,ids]])=>btn("compare-preset",name,k,"pill"+active(used===ids.join(",")))).join("")}</div>
    <div class="chosen">${selected.map((p,i)=>`<div style="--c:${colors[i]}" class="pick card"><div class="top"><small>${dot(colors[i])} ${esc(directions[p.group])}</small>
      ${btn("compare-remove",icon("x",15),p.id,"bare",`aria-label="移除${esc(p.title)}" ${all.length===1?"disabled":""}`)}</div>
      ${btn("open",esc(p.title),p.id,"text pick-title")}<small>${compact(p.start)} – ${compact(p.end)}</small></div>`).join("")}</div>
    ${selected.some(p=>p.archive||p.status==="事后筛选")?`<div class="notice">${icon("info")}含事后选参、静态成分或旧模型。各组成本、成交假设与样本独立性不同，仅作路径对照。</div>`:""}`;
}
function compareTable(){
  const {event,summarized:ms,from,to}=current;
  const cols=event?["方案","笔均","胜率","已结","未结","入场日数","日等权","去最佳日","口径","费用"]:
    ["方案","累计收益","胜率","已结","期末未结","笔均","最大回撤","结算方式","费用"];
  const values=ms.map(m=>[m.p.title,event?m.avg:m.total,m.win,m.n,m.open,
      ...(event?[m.daily.length,m.dayMean,m.without]:[m.avg,m.dd]),DB.modes[m.mode],m.p.cost]);
  current.compareData={cols,values};
  return `<section class="card panel"><div class="top"><h2>共同区间结果</h2>${btn("export-compare",icon("down")+" 导出对比","","text")}</div>
    <p class="muted">${rangeLabel(from,to)} · ${event?"事件按入场日归属，组间可重叠":"未重跑交易，持仓沿用原账户。历史汇总在截取后无法显示胜率和笔数。"}</p>
    <div class="scroll"><table><thead><tr>${cols.map(c=>`<th>${c}</th>`).join("")}</tr></thead><tbody>
    ${ms.map((m,i)=>`<tr><td>${dot(colors[i])}${btn("open",esc(m.p.title),m.p.id,"text")} ${badge(m.p.status)}</td>
    <td>${event?delta(m.avg,3):delta(m.total)}</td><td>${pc(m.win,false)}</td><td>${fmt(m.n)}</td><td>${fmt(m.open)}</td>
    ${event?`<td>${fmt(m.daily.length)}</td><td>${delta(m.dayMean,3)}</td><td>${delta(m.without,3)}</td>`:
      `<td>${delta(m.avg,3)}</td><td>${pc(m.dd,false)}</td>`}
    <td>${DB.modes[m.mode]}</td><td>${esc(m.p.cost)}</td></tr>`).join("")}</tbody></table></div></section>`;
}
function annual(){
  const {years,compare,event,all,from,to,main}=current;
  const periods=years.map(y=>{
    const [a,b]=limits(y);
    return {y,a,b,ms:all.map(rec=>summarize(rec,a,b,!compare&&S.settled))};
  });
  let head,rows;
  const yearLink=r=>btn("period",r.y+" "+icon("more",12),r.y,"text",`aria-label="查看 ${r.y} 年"`);
  const css=r=>active(r.a===from&&r.b===to);
  if(compare){
    head=["年份",...all.map(v=>v.p.title)];
    rows=periods.map(r=>`<tr class="${css(r)}"><td>${yearLink(r)}</td>${r.ms.map((m,i)=>`<td>${dot(colors[i])}${event?delta(m.avg,3):delta(m.total)}<small>${pc(m.win,false)} / ${fmt(m.n)} 笔</small></td>`).join("")}</tr>`);
  }else{
    head=event?["年份","笔均","胜率","已结","入场日数","日等权","去最佳日"]:["年份","累计收益","最大回撤","胜率","已结","笔均","期末未结"];
    rows=periods.map(r=>{
      let m=r.ms[0];
      return `<tr class="${css(r)}"><td>${yearLink(r)}</td>${event?
        `<td>${delta(m.avg,3)}</td><td>${pc(m.win,false)}</td><td>${fmt(m.n)}</td><td>${fmt(m.daily.length)}</td><td>${delta(m.dayMean,3)}</td><td>${delta(m.without,3)}</td>`:
        `<td>${delta(m.total)}</td><td>${pc(m.dd,false)}</td><td>${pc(m.win,false)}</td><td>${fmt(m.n)}</td><td>${delta(m.avg,3)}</td><td>${fmt(m.open)}</td>`}</tr>`;
    });
  }
  const note=event?"事件按入场年度分组":"自然年连续持仓 · 年初净值归一 · 回撤按年重置";
  return `<section id="yearly" class="card panel year-panel">
    <div class="top"><h2>分年表现</h2>${!compare&&main.p.tag?btn("grid-open","查看空仓重启 "+icon("arrow",13),"annual_reset","text"):""}</div>
    <p class="muted">${note}${compare?(event?" · 笔均 / 胜率 / 已结":" · 累计 / 胜率 / 已结"):""} · 点击年份切换</p>
    <div class="scroll"><table><thead><tr>${head.map(k=>`<th>${esc(k)}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div></section>`;
}
function distribution(){
  const {main:m,event}=current;
  let label="收益分布",desc=event?"已结事件 · 每笔等权":"已平仓交易 · 每笔等权";
  let values=m.returns;
  if(m.p.aggregate){
    const nav=m.line.values;
    label="单日收益分布";desc="历史曲线 · 含空仓日";
    values=nav.map((v,i)=>(v/(nav[i-1]??1)-1)*100);
  }
  const bins=[-Infinity,-10,-5,-2,0,2,5,10,Infinity];
  const names=["低于 −10%","−10 ~ −5%","−5 ~ −2%","−2 ~ 0%","0 ~ 2%","2 ~ 5%","5 ~ 10%","≥ 10%"];
  const counts=bins.slice(0,-1).map((x,i)=>values.filter(v=>v>=x&&v<bins[i+1]).length);
  const high=Math.max(...counts,1);
  return `<section class="card panel dist"><div class="top"><h2>${label}</h2><small>${fmt(values.length)} 个样本</small></div><p class="muted">${desc} · 左闭右开</p>
    <div class="hist">${counts.map((n,i)=>`<div><span>${names[i]}</span><i><b style="width:${100*n/high}%;background:${i<4?"#328e80":"#d47360"}"></b></i><strong>${fmt(n)}</strong></div>`).join("")}</div></section>`;
}
function heatmap(){
  const {sessions,all,years,event,from,to}=current;
  const months=uniq(sessions.map(d=>d.slice(0,6)));
  return `<section class="card panel"><div class="top"><h2>月度${event?"笔均收益":"收益率"}</h2><small>完整回放窗口 · 点击月份截取区间</small></div>
    <div class="scroll"><table class="heat"><thead><tr><th>年份</th>${Array.from({length:12},(_,i)=>`<th>${i+1} 月</th>`).join("")}</tr></thead><tbody>
    ${years.map(y=>`<tr><td>${y}</td>${Array.from({length:12},(_,i)=>{
      const key=y+String(i+1).padStart(2,"0");
      if(!months.includes(key))return "<td>—</td>";
      const [a,b]=limits(key),m=summarize(all[0],a,b,S.settled);
      const v=event?m.avg:m.total,opacity=Math.max(.065,Math.min(.35,Math.abs(v)/(event?17:60)));
      const tone=v>0?"207,76,46":v<0?"22,138,114":"151,166,184";
      return `<td>${btn("period",pc(v,true,2),key,"heat-item "+color(v)+active(a===from&&b===to),
      `style="background:rgba(${tone},${opacity})" title="${rangeLabel(a,b)} · ${fmt(m.n)} 笔"`)}</td>`;
    }).join("")}</tr>`).join("")}</tbody></table></div></section>`;
}
const TRADE_HEADERS=["代码","名称","买入日","卖出日","已结收益%","分类","信号日","退出原因","买价","卖价","备注","期末浮动%","买入时刻","卖出时刻"];
function tradePanel(){
  const m=current.main,p=m.p;
  if(p.aggregate)return `<section class="panel card top" id="ledger"><p>原档只提供日曲线和汇总指标，无法恢复逐笔交易。</p>${btn("files","核对原档",p.id,"text")}</section>`;
  const groups=uniq(m.rows.map(t=>t[5])).filter(Boolean).sort();
  const groupFilter=groups.length>=2&&groups.length<=160;
  if(!groups.includes(S.tGroup))S.tGroup="";
  return `<section class="card panel" id="ledger">
    <div class="top"><h2>${current.event?"事件明细":p.unit?"日组合明细":"交易明细"}</h2>
    <div class="row">${btn("files",icon("book",15)+" 原始资料",p.id,"text")}${btn("export-trades",icon("down",15)+" 导出筛选结果","","text")}</div></div>
    <p class="muted">${esc(p.price||"原报告报价")} · ${current.event?"按入场日筛选":"按卖出日归属，含期末尚未平仓记录"} · 点击记录查看详情</p>
    <div class="row filters"><label class="input-wrap">${icon("search",15)}<input id="trade-q" value="${attr(S.tradeQ)}" placeholder="代码、名称、主题、角色或卖点" aria-label="查找交易"></label>
    ${select("result-filter",[["","全部状态"],["win","盈利"],["loss","亏损"],["flat","持平"],["open","未结"]],S.result,"盈亏状态")}
    ${groupFilter?select("group-filter",[["","全部分类"],...groups.map(v=>[v,v])],S.tGroup,"分类"):""}
    <small id="n-found"></small></div><div id="trade-data"></div></section>`;
}
function tradeBody(){
  if(!$("#trade-data"))return;
  const m=current.main;
  const filtered=m.rows.filter(t=>{
    if(S.tGroup&&t[5]!==S.tGroup)return false;
    if(S.tradeQ&&!match(t.join(" "),S.tradeQ))return false;
    return !S.result||({win:t[4]>0,loss:t[4]<0,open:!t[3],flat:t[4]===0})[S.result];
  });
  const idx=DB.columns.indexOf(S.sort);
  filtered.sort((a,b)=>{
    const x=a[idx],y=b[idx];
    if(x==null||x==="")return y==null||y===""?0:1;
    if(y==null||y==="")return -1;
    return (S.desc?-1:1)*(typeof x==="string"?x.localeCompare(y,"zh"):x-y);
  });
  current.filtered=filtered;
  const size=12;
  S.tpage=Math.max(0,Math.min(S.tpage,Math.ceil(filtered.length/size)-1));
  const header=[["code","代码 / 名称"],["group","分类"],["signal","信号日"],["entry","买入"],["exit","卖出"],["buy","买价"],["sell","卖价"],["ret","收益率"],["reason","原因"]];
  $("#n-found").textContent="匹配 "+fmt(filtered.length)+" 条";
  const row=(t,i)=>`<tr class="clickable" data-do="trade-open" data-v="${i}"><td>${btn("trade-open",esc(t[0]),i,"text")}<small>${esc(t[1])}</small></td><td>${esc(t[5]||"—")}</td><td>${date(t[6])}</td>
    <td>${date(t[2])}<small>${esc(t[12])}</small></td><td>${date(t[3])}<small>${esc(t[13])}</small></td>
    <td>${money(t[8])}</td><td>${money(t[9])}</td><td>${t[3]?delta(t[4],3):badge("未结")}</td>
    <td class="reason" title="${attr(t[7])}">${esc(t[7]||"—")}</td></tr>`;
  $("#trade-data").innerHTML=filtered.length?`<div class="scroll"><table class="trades"><thead><tr>${header.map(([k,l])=>`<th>${btn("trade-sort",l+(k===S.sort?(S.desc?" ↓":" ↑"):""),k,"th")}</th>`).join("")}</tr></thead>
    <tbody>${filtered.slice(S.tpage*size,(S.tpage+1)*size).map((t,i)=>row(t,i+S.tpage*size)).join("")}</tbody></table></div>${pages(filtered.length,S.tpage,"trade-page",size)}`:
    empty("没有匹配的交易，请调整筛选或区间。");
}
function tradeOpen(i){
  const t=current.filtered[i],m=current.main;
  modal(t[0]+" "+t[1],`<h3>${esc(m.p.title)}</h3><p class="muted">${esc(m.p.price||m.p.cost)}</p><dl class="trade-info">
   ${[[TRADE_HEADERS[5],t[5]],["信号日",date(t[6])],["买入",date(t[2])+" "+(t[12]||"")],["买入价",money(t[8])],
     ["卖出",date(t[3])+" "+(t[13]||"")],["卖出价",money(t[9])],["已结收益",pc(t[4],true,4)],
     ["浮动收益",pc(t[11],true,4)],["原因",t[7]],["补充",t[10]]].map(([k,v])=>`<dt>${k}</dt><dd>${esc(v||"—")}</dd>`).join("")}
   </dl><div class="top">${btn("files","查看来源",m.p.id,"text")}${btn("trade-focus","定位持有区间",i,"primary")}</div>`);
}

async function paintStudies(seq){
  const ids=S.page==="study"?[S.id]:S.choice;
  if(!ids.every(id=>cache.has(id)))$("#workspace").innerHTML=spin("读取回放明细…");
  const all=await Promise.all(ids.map(async id=>({p:byId.get(id),t:await unpack(id)})));
  if(seq!==paintTick)return;
  const ctx=current=formContext(all);
  if(ctx.empty){
    $("#workspace").innerHTML=comparisonIntro()+empty("方案间没有共同交易日。移除一个方案或选择其他回放窗口。");
    return;
  }
  const p=ctx.main.p;
  $("#workspace").innerHTML=ctx.compare?
    comparisonIntro()+chartCard()+compareTable()+annual():
    intro(p)+kpis(ctx.main)+
    `<div class="split">${chartCard()}${rulesCard(p)}</div><div class="split lower">${annual()}${distribution()}</div>`+
    heatmap()+relatedPlaceholder(ctx.main)+coreExtra(ctx.main)+tradePanel();
  drawPlot();tradeBody();
  if(!ctx.compare)await Promise.all([paintRelated(seq),renderTrial()]);
}
function studyChange(node){
  const p=byId.get(S.id);
  if(node.id==="choose-strategy")navigate("study",{id:node.value});
  else if(node.id==="choose-family")navigate("study",{id:profiles.find(x=>x.group===p.group&&x.family===node.value).id});
  else if(["choose-core","choose-period","choose-source"].includes(node.id)){
    const k=$("#choose-core").value;
    const id=byId.has(k)?k:["core",k,$("#choose-source")?.value||"sw",$("#choose-period")?.value||"long"].join("-");
    navigate("study",{id});
  }else if(node.id==="from"||node.id==="to"){
    setPeriod($("#from").value.replaceAll("-",""),$("#to").value.replaceAll("-",""));
  }else if(node.id==="benchmark"){S.index=node.checked;urlSync();drawPlot();}
  else if(node.id==="event-asof"){S.asof=node.checked;paint();}
  else if(node.id==="result-filter"){S.result=node.value;S.tpage=0;tradeBody();}
  else if(node.id==="group-filter"){S.tGroup=node.value;S.tpage=0;tradeBody();}
}
function studyAction(op,v,node){
  if(op==="day-shift"){dayReport(+v);return;}
  if(op==="period-day"){dismiss();setPeriod(v,v);return;}
  if(op==="role-period"){
    $("#role-cost").innerHTML=roleComparison(v);
    $("#role-cost .active")?.focus({preventScroll:true});
  }else if(op==="role-compare"){
    S.choice=COMPS[v][1].slice();S.compareKind="account";cleanRange();navigate("compare");
  }else if(op==="uniform"){
    $("#same-cost").innerHTML=costComparison(v);
    $("#same-cost .active")?.focus({preventScroll:true});
  }else if(op==="compare-home"){
    const keys=$("#retired-research")?.open?Object.keys(homeChoices):["p01","core"];
    S.choice=keys.map(k=>featured[k]).filter(id=>byId.get(id).mode!=="event").slice(0,5);
    S.compareKind="account";cleanRange();navigate("compare");
  }else if(op==="period")setPeriod(...limits(v));
  else if(op==="settle"){S.settled=v==="realized";paint();}
  else if(op==="metric"){S.chart=v;paint();}
  else if(op==="details")$(current.main.p.aggregate?"#yearly":"#ledger").scrollIntoView({behavior:"smooth"});
  else if(op==="export-curve")exportCurve();
  else if(op==="start-compare")addComparison(v,true);
  else if(op==="compare-preset"){
    S.choice=COMPS[v][1].slice();S.compareKind=byId.get(S.choice[0]).mode==="event"?"event":"account";cleanRange();paint();
  }else if(op==="compare-search")search(true);
  else if(op==="compare-add")addComparison(v);
  else if(op==="compare-remove"&&S.choice.length>1){S.choice=S.choice.filter(x=>x!==v);cleanRange();paint();}
  else if(op==="export-compare"){
    const {cols,values}=current.compareData;
    download("共同区间_"+current.from+"_"+current.to,["开始","结束",...cols.map((c,i)=>[1,2,5,6,7].includes(i)&&!["入场日数","结算方式"].includes(c)?c+"%":c)],values.map(r=>[current.from,current.to,...r]));
  }else if(op==="trade-page"){S.tpage=+v;tradeBody();$("#ledger").scrollIntoView({block:"start"});}
  else if(op==="trade-sort"){S.desc=v===S.sort?!S.desc:true;S.sort=v;S.tpage=0;tradeBody();}
  else if(op==="trade-open")tradeOpen(+v);
  else if(op==="trade-focus"){
    const t=current.filtered[+v];dismiss();setPeriod(t[2],t[3]||current.to);window.scrollTo({top:0,behavior:"smooth"});
  }else if(op==="export-trades"){
    download(current.main.p.title+"_"+current.from+"_"+current.to,["方案","价格口径",...TRADE_HEADERS],current.filtered.map(t=>[current.main.p.title,current.main.p.price,...t]));
  }
}

const liveRoleId="lab-cond-peer-12-4-19-1-full";
const homeChoices={
  p01:[...(byId.has(liveRoleId)?[liveRoleId]:[]),"p01-standard","p01-standard_cash","p01-rotation","p01-standard-double"],
  hmq:["hmq-base","hmq-moderate","hmq-open-baseline","hmq-open-moderate","hmq-rise-moderate"],
  core:["core-balanced-fine-long","core-balanced-sw-long","core-friday-sw-long","core-friday-fine-long","core-frozen-sw-long","core-wave-sw-long","core-annual-sw-long",
    ...["lab-safety-peer-full","lab-locked-peer-full","lab-coverage-peer-full","lab-safety-theme-full"].filter(k=>byId.has(k))],
  theme:["theme-observed-touch","theme-observed-confirm","theme-correlation-touch","theme-correlation-confirm","theme-correlation-above",
    ...["multirole-observed-confirm","multirole-observed-touch","multirole-correlation-confirm"].filter(k=>byId.has(k))],
  blog:["weibo-open","weibo-low","weibo-confirm","weibo-fresh","weibo-ma20","bili-a","bili-b-all"],
  discovery:["d01-verify-repair-1","d02-verify-breadth-10","d02-verify-double_slippage","d01-verify-double_slippage"]
};
const featured={...presets,p01:homeChoices.p01[0],core:"core-balanced-fine-long"};
const homeDescription={
  p01:"旧 P01 对照 · 使用原档的换仓条件及回放费用",
  hmq:"纸面观察 · 14:50 观察，14:51 尝试买入",
  core:"原始账户 · 零费用，事前冻结方案未通过复核，其余为事后筛选",
  theme:"分钟事件 · 已观测成员样本很少，代理组与静态回填单列",
  blog:"历史样本 · 不能代表当前追踪台账",
  discovery:"分段复核 · D01 和 D02 均未通过"
};
function sparkline(m,group){
  const event=m.mode==="event";
  const values=event?m.daily:m.line.total;
  if(!values.length)return empty("无已结事件");
  const w=384,h=66,span=Math.max(1,values.length-1);
  const min=Math.min(0,...values),max=Math.max(0,...values),scale=Math.max(.01,max-min);
  const y=v=>fixed1(6+(max-v)/scale*(h-12));
  const last=values.at(-1),tint=event?"#158877":"#266bbe";
  const axis=`<line x1="0" y1="${y(0)}" x2="${w}" y2="${y(0)}" stroke="#b5c7d3" stroke-width=".85" stroke-dasharray="3 3"/>`;
  let shape="";
  if(event){
    const dx=w/values.length,bw=Math.min(32,dx*.78);
    shape=values.map((v,i)=>`<rect x="${fixed1((i+.5)*dx-bw/2)}" width="${fixed1(bw)}" height="${Math.max(.6,Math.abs(y(v)-y(0)))}" y="${Math.min(y(v),y(0))}" fill="${v<0?"#379885":"#d1715d"}" rx="${bw>6?2:0}"><title>${date([...m.grouped.keys()][i])} · ${pc(v,true,3)}</title></rect>`).join("");
  }else{
    const line=values.map((v,i)=>`${i?"L":"M"}${fixed1((w-4)*i/span)} ${y(v)}`).join("");
    shape=`<defs><linearGradient id="spark-${group}" x1="0" y1="0" x2="0" y2="1"><stop stop-color="${tint}" stop-opacity=".2"/><stop offset="1" stop-color="${tint}" stop-opacity=".015"/></linearGradient></defs><path d="${line}V${h}H0Z" fill="url(#spark-${group})"/>
     <path d="${line}" stroke="${tint}" stroke-width="1.6" fill="none" stroke-linejoin="round"/><circle cx="${w-4}" cy="${y(last)}" r="3" fill="${tint}"/>`;
  }
  return `<svg width="100%" height="66" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="${event?"有成交日的事件日均值":"从账户初始权益计算的累计收益"}">${axis}${shape}</svg>`;
}
function overviewCard(m,group){
  const p=m.p,event=p.mode==="event";
  const options=homeChoices[group].filter(k=>byId.has(k));
  const first=event?m.avg:m.total;
  const dateSpan=event?[...m.grouped.keys()]:[p.start,p.end];
  const others=event?["入场日数",fmt(m.daily.length)+" 日"]:["最大回撤",pc(m.dd,false)];
  return `<div class="top">
    <h2>${btn("open",esc(group==="p01"?"P01 选股":directions[group])+icon("more",15),p.id,"text")}</h2>
    ${badge(p.status)}
  </div><div class="home-select">${select("home-"+group,options.map(k=>[k,k===liveRoleId?"角色单仓 12/4/19 · 本地方案回放":shortTitle(byId.get(k))]),p.id,"切换"+directions[group]+"的展示方案")}</div>
  <div class="home-metrics">
    <div><small>${event?"事件笔均":"累计收益率"}</small><strong class="${color(first)}">${pc(first,true,event?3:2)}</strong></div>
    <div><small>${p.unit?"组合日胜率":"胜率"} · ${fmt(m.n)} ${p.unit?"日":"笔"}</small><b>${pc(m.win,false)}</b></div>
    <div><small>${others[0]}</small><b>${others[1]}</b></div>
  </div>
  <div class="spark" data-do="open" data-v="${p.id}" title="查看${esc(p.title)}回放">${sparkline(m,group)}</div>
  <div class="top spark-dates"><small>${date(dateSpan[0])}</small><small>${event?"有已结事件的入场日":p.mode==="settled"?"平仓结算":"收盘盯市"}</small><small>${date(dateSpan.at(-1))}</small></div>
  <div class="home-note">${["blog","hmq","discovery"].includes(group)?`<b>${esc(DB.groupStatus[group])}</b> · `:""}${esc(p.id===liveRoleId?"本地目标 · 2026-12-14 收盘起 · 含选参期的历史模拟":p.roleLab?p.cost+" · "+p.status+" · 研究对照":homeDescription[group])}</div>
  <div class="top home-actions">${btn("lib-open",fmt(profiles.filter(x=>x.group===group).length)+" 个视图",group,"text")}
    ${btn("grid-open",p.roleLab?"同费对照":"查参数",p.related||starts[group],"text")}
    ${btn("open","查看回放 "+icon("arrow",14),p.id,"text")}</div>`;
}
async function setFeatured(node){
  const id=node.value,k=node.id.slice(5);
  featured[k]=id;
  const p=byId.get(id),t=await unpack(id);
  if(featured[k]!==id||S.page!=="home")return;
  $("#feature-"+k).innerHTML=overviewCard(summarize({p,t},p.start,p.end),k);
}
function roleComparison(period="roles"){
  const items=COMPS[period][1].map(k=>byId.get(k));
  const window=period==="roles"?"full":period==="rolereview"?"reset-review":"reset-short";
  items.push(...[1,3].map(n=>byId.get("lab-cond-peer-0-4-19-"+n+"-"+window)));
  items.push(...[1,3].map(n=>byId.get("lab-cond-peer-12-4-19-"+n+"-"+window)));
  items.push(byId.get("lab-safety-peer-"+window));
  const labels=["标准 P01","仅改买点","原卖点加跟随弱","跟随弱替代 · 单仓","跟随弱替代 · 三仓","入场避弱 · 单仓","入场避弱 · 三仓","同群强优先并避弱 · 单仓","同群强优先并避弱 · 三仓","独立核心票 · 混合回稳"];
  const makeRow=(p,title)=>{
    const m=p.metrics;
    return `<tr><td>${btn("open",title,p.id,"text")}</td><td>${fmt(m.n)}</td><td>${pc(m.win,false)}</td>
      <td class="${color(m.total)}"><b>${pc(m.total)}</b></td><td>${pc(m.dd,false)}</td><td>${pc(m.mean,true)}</td></tr>`;
  };
  const rows=items.map((p,i)=>makeRow(p,labels[i]));
  const samePrice=[
    makeRow(items[0],"标准 P01"),
    ...[[0,0,"避弱 · 保留原卖点"],[0,8,"避弱 · 原卖点加跟随弱"],[0,39,"避弱 · 仅回撤和到期"],
      [0,19,"避弱 · 跟随弱替代"],[12,19,"强群优先并避弱 · 跟随弱替代"]].map(
        ([pool,sell,title])=>makeRow(byId.get(`lab-orig-peer-${pool}-4-${sell}-${window}`),title)
      )
  ];
  const tabs=[["roles","全期"],["rolereview","2026 重启"],["roleshort","47 日重启"]].map(([id,name])=>
    btn("role-period",name,id,active(id===period),`aria-pressed="${id===period}"`)).join("");
  return `<div class="top"><div><h2>P01 与行情角色 · 同期同费</h2>
    <p class="muted">${date(items[0].start)} – ${date(items[0].end)} · 期初空仓 · 往返 0.36908% · 价格联动库</p></div>
    <div class="seg">${tabs}</div></div>
    <div class="scroll"><table aria-label="角色与 P01 同费比较"><thead><tr>
      <th>点击查看交易</th><th>平仓笔数</th><th>净胜率</th><th>累计净收益</th><th>最大回撤</th><th>笔均净收益</th>
    </tr></thead><tbody>${rows.join("")}</tbody></table></div>
    <p class="muted">第 2 至 9 项均要求 5.5% ＜ 信号日涨幅 ≤ 9.5%，开盘涨幅 ＜ 3%。剔除本股，弹性或小弟任一组至少两只、至少六成下跌且平均跌幅 ≥ 1% 算弱。第 6 至 9 项在信号日剔除跟随弱，卖点仍为跟随弱替代。其中第 8、9 项将同群强者优先。第 8 项对应 2026-12-14 收盘起的本地单仓配置，外部调度另行核对。所有结果均为研究回放，2026 年已参与选参。</p>
    <div class="top"><div class="row">${btn("role-compare","比较前五项",period,"primary")}
    ${btn("grid-open","候选和买卖点","role-grid","text")}${btn("grid-open","固定买入看卖点","role-sells","text")}
    ${btn("grid-open","每天首名和全部机会","role-opportunity","text")}${btn("grid-open","同日选股对照","role-sameday","text")}
    ${btn("grid-open","5.5% 局部表","role-local","text")}${btn("grid-open","完整联动网格","role-combos","text")}
    ${btn("grid-open","5.5% 附加角色","role-extra","text")}${btn("grid-open","延迟成交","role-extra-time","text")}
    ${btn("grid-open","选参风险","role-risk","text")}${btn("grid-open","独立选股参数","role-axes","text")}
    ${btn("grid-open","同费回放","role-comparison","text")}</div>
    ${link("research/p01/roles/README.md","查看方法与限制")}</div>
    <details class="more-filters" id="role-original"><summary>保留 P01 价格条件，只改同行与卖点</summary>
    <p class="muted">沿用信号涨幅大于 6%、开盘涨幅低于 9.5% 的单仓条件。上方的时间按钮同时切换本表。退出都保留回撤和到期。</p>
    <div class="scroll"><table aria-label="原价格条件联动"><thead><tr>
      <th>点击查看交易</th><th>平仓笔数</th><th>净胜率</th><th>累计净收益</th><th>最大回撤</th><th>笔均净收益</th>
    </tr></thead><tbody>${samePrice.join("")}</tbody></table></div></details>
    <details class="more-filters" id="role-evidence"><summary>避弱和强股优先的贡献</summary>
    <p class="muted">保持入场日与证券不变，可以单独看卖点。允许提前卖出后重选，结果会包含后续开仓的影响。</p>
    <div class="row">
    ${btn("grid-open","固定日期看入场","role-decision","text")}${btn("grid-open","固定买入看退出","role-fixed","text")}
    ${btn("grid-open","随机排序或剔除","role-shuffle","text")}${btn("grid-open","更换角色与退出参数","role-dependence","text")}
    ${btn("grid-open","信号日候选与拟单","role-decisions","text")}${btn("grid-open","附加方案选参风险","role-search","text")}
    ${btn("grid-open","价格和角色逐项开关","role-switches","text")}${btn("grid-open","各项改动平均贡献","role-effects","text")}
    ${link("research/p01/roles/FILTERS.md","读避弱与强股优先复核")}</div></details>`;
}
function costComparison(period="full"){
  const evidence=DB.uniform[period];
  if(!evidence)return "";
  const visible=evidence.accounts.map(a=>`<tr>
    <td>${esc(a.title)}</td><td>${fmt(a.closed)}</td><td>${pc(a.win_pct,false)}</td>
    <td class="${color(a.return_pct)}"><b>${pc(a.return_pct)}</b></td><td>${pc(a.drawdown_pct,false)}</td>
    <td>${a.carry_in} / ${a.open_end}</td></tr>`);
  const choices=[["full","全期"],["last47","末 47 日"]].map(([id,label])=>
    btn("uniform",label,id,active(id===period),`aria-pressed="${id===period}"`)).join("");
  return `<div class="top"><div><h2>同成本对照 · P01 与原日线核心票</h2>
    <p class="muted">${date(evidence.start)} – ${date(evidence.end)} · ${fmt(evidence.sessions)} 个交易日 · 统一往返 ${evidence.cost_pct}% · 不限制本金规模</p></div>
    <div class="seg">${choices}</div></div>
    <div class="scroll"><table aria-label="同成本账户对照"><thead><tr>
    <th>连续账户</th><th>平仓笔数</th><th>净胜率</th><th>累计净收益</th><th>最大回撤</th><th>期初 / 期末持仓</th></tr></thead>
    <tbody>${visible.join("")}</tbody></table></div>
    <div class="top"><small>按原成交记录重估费用。末 47 日沿用原持仓。均衡与周五方案均经事后筛选，尚未上线。</small>
    ${link("artifacts/subjective/p01_core_costs_20261213/REPORT.md","查看核对报告")}</div>`;
}
async function overview(seq){
  const groups=Object.keys(homeChoices);
  const cards=Object.fromEntries(await Promise.all(groups.map(async k=>{
    const id=featured[k],p=byId.get(id),t=await unpack(id);
    return [k,`<section class="card home-card" id="feature-${k}">${overviewCard(summarize({p,t},p.start,p.end),k)}</section>`];
  })));
  if(seq!==paintTick)return;
  $("#workspace").innerHTML=`<div class="top landing">
    <div><div class="eyebrow">沪深主板研究 &nbsp; / &nbsp; 本地快照 · ${date(DB.through)}</div>
    <h1>回测总览</h1><p class="muted">卡片保留各自的样本和费用。比较 P01 和核心票时，请看下方同成本对照。</p></div>
    <div class="row">${btn("lib-open",icon("list")+" 全部视图 · "+fmt(profiles.length),"")}
    ${btn("compare-home",icon("compare")+" 对比展开的原始账户","","primary")}</div>
  </div>
  <div class="business-grid">
    <section class="online-area" aria-label="线上系统">
      <div class="top section-heading"><h2>线上系统</h2>${link("online/README.md","运行手册")}</div>
      ${cards.p01}
    </section>
    <section class="research-area" aria-label="策略研究">
      <div class="top section-heading"><h2>策略研究</h2><div class="row">
        ${btn("open","P01 改进 · 信号涨幅上限","p01-no_limit","text")}
        ${link("research/concept_roles/README.md","概念角色说明")}</div></div>
      <div class="role-grid">${cards.core}${cards.theme}</div>
    </section>
  </div>
  ${COMPS.roles?`<section class="card cost-card" id="role-cost">${roleComparison()}</section>`:""}
  ${DB.uniform.full?`<section class="card cost-card" id="same-cost">${costComparison()}</section>`:""}
  <details id="retired-research"><summary>研究留档与追踪 <span>回马枪 H01 · 博主推荐 · Codex 自主策略</span></summary>
    <div class="home-grid">${cards.hmq}${cards.blog}${cards.discovery}</div>
    <div class="top"><p class="muted">保留历史结果供核对。展开后账户可一起对比，事件仍单列。</p>${link("research/LESSONS.md","查看结项依据")}</div>
  </details>
  <section class="card archive-card top"><div><h2>历史专题与扩展试验</h2>
  <p class="muted">QuantBox · V7 参数扫描 · 旧版组合 · 因子与价值研究 · 选股实验室</p></div>
  <div class="row">${btn("grid-open","大参数表","core-all")}${btn("lib-open","历史专题 "+icon("arrow",14),"archive")}</div></section>`;
}
