// 回放页的同组方案共享同一日期边界。核心票的独立重启窗口不与连续持仓混用。
function relatedProfiles(selected){
  if(selected.group==="archive"&&!["QuantBox","低吸短持"].includes(selected.family))return [];
  const peers=profiles.filter(p=>{
    if(selected.group!==p.group||selected.mode!==p.mode||p.start!==selected.start||p.end!==selected.end)return false;
    if(selected.tag)return selected.source===p.source&&selected.period===p.period;
    if(selected.roleLab||p.roleLab)return Boolean(selected.roleLab)===Boolean(p.roleLab)&&selected.family===p.family;
    if(p.group==="core"||p.group==="blog"||p.group==="archive")return p.family===selected.family;
    if(p.group==="p01")return Boolean(p.archive)===Boolean(selected.archive);
    return true;
  });
  return peers.length>=2?peers:[];
}
function relatedPlaceholder(m){
  const peers=relatedProfiles(m.p);
  if(!peers.length)return "";
  const dates=rangeLabel(m.a,m.b);
  const suffix=m.mode==="event"?"入场事件可重叠":m.mode==="settled"?"本表采用原平仓点":"按各账户原始成本";
  return `<section class="card panel" id="peers">
    <div class="top"><h2>同组方案 <small>${peers.length} 个视图</small></h2>
    <div class="row">${btn("peers-csv",icon("down",15)+" 导出","","text")}${btn("peers-compare",icon("compare",15)+" 比较勾选方案","","primary")}</div></div>
    <p class="muted">${dates} · ${suffix} · 选择 2 至 5 项叠加曲线。${m.p.hasRealized&&S.settled?"对比页统一显示收盘盯市。":""}</p>
    <div id="peers-data">${spin("加载同组方案…")}</div>
  </section>`;
}
async function paintRelated(seq){
  const ctx=current, m=ctx.main;
  if(!$("#peers-data"))return;
  const peers=relatedProfiles(m.p);
  const list=await Promise.all(peers.map(async p=>p.id===m.p.id?m:summarize({p,t:await unpack(p.id)},m.a,m.b,S.settled)));
  if(seq!==paintTick)return;
  const other=list.find(r=>r.p!==m.p);
  ctx.peerSet={list,selected:new Set([m.p.id,other.p.id]),key:"",desc:true};
  showPeers();
}
function peerValues(m){
  return [m.p.title,m.p.status,m.n,m.win,...(m.mode==="event"?[m.avg,m.daily.length,m.dayMean,m.without]:[m.total,m.dd,m.avg]),m.open,m.p.cost];
}
function showPeers(){
  const {main,event,peerSet:s}=current;
  const headers=["方案","状态","已结","胜率%",...(event?["笔均%","入场日数","日等权%","去最佳日%"]:["累计%","最大回撤%","笔均%"]),"未结","费用"];
  s.headers=headers;
  const records=s.list.map(m=>[m,peerValues(m)]);
  if(s.key!==""){
    records.sort(([,a],[,b])=>{
      const u=a[s.key],v=b[s.key];
      if(u==null)return v==null?0:1;
      if(v==null)return -1;
      return (s.desc?-1:1)*SgCompare(u,v);
    });
  }
  s.table=records.map(r=>r[1]);
  $("#peers-data").innerHTML=`<div class="scroll peer-list"><table><thead><tr><th>勾选</th>${headers.map((h,i)=>`<th>${btn("peers-sort",h+(s.key===i?(s.desc?" ↓":" ↑"):""),i,"th")}</th>`).join("")}</tr></thead>
   <tbody>${records.map(([m,row])=>`<tr class="${active(m.p===main.p)}">
    <td><input type="checkbox" class="peer-check" aria-label="对比${attr(m.p.title)}" value="${attr(m.p.id)}" ${s.selected.has(m.p.id)?"checked":""}></td>
    <td>${btn("peer-open",esc(shortTitle(m.p)),m.p.id,"text")}</td>
    <td>${badge(m.p.status)}</td>${row.slice(2).map((v,i)=>`<td>${cell(v,headers[i+2])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
function changePeer(node){
  const ids=current.peerSet.selected;
  if(node.checked&&ids.size>=5){node.checked=false;toast("最多选择 5 项");return;}
  if(node.checked)ids.add(node.value);else ids.delete(node.value);
}
function peerAction(op,v){
  const {main,peerSet:s,event}=current;
  if(!s)return;
  if(op==="peers-sort"){
    s.desc=s.key===+v?!s.desc:true;s.key=+v;showPeers();return;
  }
  if(op==="peers-csv"){
    download("同组方案_"+main.a+"_"+main.b,["起始","结束",...s.headers],s.table.map(r=>[main.a,main.b,...r]));return;
  }
  if(op==="peer-open"){
    if(main.p.id===v){window.scrollTo({top:0,behavior:"smooth"});return;}
    navigate("study",{id:v,dates:[main.a,main.b],settled:S.settled});return;
  }
  if(s.selected.size<2){toast("请至少勾选两项");return;}
  S.choice=Array.from(s.selected);S.compareKind=event?"event":"account";
  navigate("compare",{dates:[main.a,main.b]});
}

// 单维度试验具备独立的重启窗口，不能由图表拖选得到。按来源、规则和窗口严格匹配。
function coreExtra(m){
  if(!m.p.tag)return "";
  const p=m.p;
  const available=!["return","win"].includes(p.tag);
  const options=Object.entries(DB.labels.periods).filter(([k])=>["long","review","short"].includes(k));
  const span=options.some(([k])=>k===p.period)?p.period:"long";
  const cards=available?`<section class="card panel" id="sensitivity">
    <div class="top"><h2>只改变一个条件</h2>
    <div class="row">${select("trial-period",options,span,"独立重启窗口")}
    ${select("trial-key",[...Object.keys(p.rules).map(k=>[k,k]),...(p.tag==="wave"?[]:[["wait","等待下一轮"]])],"收盘卖点","变化维度")}</div></div>
    <p class="muted">${esc(shortTitle(p))} · 使用上方下拉框指定的原始回测窗口，独立重启。高亮为原设定。</p>
    <div id="trial-data"></div>
  </section>`:"";
  return cards+`<section class="card panel">
    <div class="top"><h2>核心票库复查</h2>${btn("grid-open","完整 11 维参数表 "+icon("arrow"),"core-all","text")}</div>
    <p class="muted">${esc(p.title)} · 原窗口平均仓位 ${pc(p.exposure,false)} · 买入受阻 ${fmt(p.blocks[0])} 次 · 卖出受阻 ${fmt(p.blocks[1])} 次</p>
    <div class="row checks">${[["dimensions","参数分布"],["annual_reset","逐年重启"],["joint_summary","星期对照"],["friday_split","日内与隔夜"],["wait_accounts","等待行情"],["factor_summary","复权核对"],["control_summary","随机对照"],["joint-all","星期联合大表"]].map(([id,t])=>btn("grid-open",t,id,"pill")).join("")}</div></section>`;
}
async function renderTrial(){
  const box=$("#trial-data");
  if(!box)return;
  const p=current.main.p,key=$("#trial-key").value,span=$("#trial-period").value;
  const table=tableMap.get(key==="wait"?"wait_accounts":"single_axis");
  const {rows}=await unpack(table.id);
  if(box!==$("#trial-data")||$("#trial-key").value!==key||$("#trial-period").value!==span)return;
  const f=table.facets;
  const hits=rows.filter(r=>r[f.source]===DB.labels.sources[p.source]&&r[f.strategy]===p.strategy&&
    r[f.period]===DB.labels.periods[span]&&(key==="wait"||r[f.dimension]===key));
  const cols=[key==="wait"?"退出策略":"取值","已结","胜率%","累计%","回撤%","未结"];
  const order=cols.map(k=>table.columns.indexOf(k));
  const anchor=key==="wait"?"原退出":"True",flag=table.columns.indexOf(key==="wait"?"退出策略":"原设定");
  if(!hits.length||order.includes(-1)){box.innerHTML=empty("原表未提供这个条件的独立回放。");return;}
  box.innerHTML=`<div class="scroll trial"><table><thead><tr>${cols.map(k=>`<th>${esc(k)}</th>`).join("")}</tr></thead>
   <tbody>${hits.map(r=>`<tr class="${active(r[flag]===anchor)}">${order.map((k,i)=>`<td>${cell(r[k],cols[i])}${i===0&&r[flag]===anchor?" "+badge("原设定"):""}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
   <div class="row tail">${btn("grid-open","查看全部试验 "+icon("arrow",14),table.id,"text")}</div>`;
}
