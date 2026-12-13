const $ = (sel, root=document) => root.querySelector(sel);
const $$ = (sel, root=document) => Array.from(root.querySelectorAll(sel));
const DB = JSON.parse($("#head-data").textContent);
const compressed = JSON.parse($("#trace-data").textContent);
$("#head-data").remove();
$("#trace-data").remove();
const profiles = DB.profiles, byId = new Map(profiles.map(p=>[p.id,p]));
const tabs = {home:"项目总览",study:"策略回放", compare:"方案对比", grids:"参数实验", live:"实盘追踪", library:"研究索引"};
const directions = DB.groups;
const dataTables = [...DB.tables,...DB.packs.map(p=>({...p,large:true,id:p.key,files:p.source}))];
const tableMap = new Map(dataTables.map(t=>[t.id,t]));
const presets = {
  p01:"p01-standard", hmq:"hmq-base", core:"core-friday-sw-long",
  theme:"theme-observed-touch", blog:"weibo-open", discovery:"d01-verify-repair-1",
  archive:"grid-main_path_grid_curves-0"
};
const starts = {p01:"p01-cases",hmq:"hmq-check",theme:"theme-periods",blog:"blog-periods",core:"qualified",discovery:"discovery",archive:"legacy-grid"};
const colors = ["#2063bb","#078775","#c17b18","#9460c1","#bd5379","#607687"];
const indexPrices = new Map(DB.index);
const indexDays = DB.index.map(p=>p[0]);
const cashLabel = {nav:"收盘盯市",settled:"平仓结算",event:"按入场日统计"};
const S = {
  page:"home", id:presets.p01, selected:{...presets}, from:"", to:"", chart:"total",
  settled:false, index:true, table:"qualified", choice:[], tradeQ:"", result:"", sort:"entry", desc:true,
  tpage:0, tGroup:"", asof:false, libType:"view", libQ:"", libG:"", libPage:0,
  compareKind:"account", libraryStatus:""
};
function esc(x){
  return String(x??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
const attr = esc;
const finite = n=>typeof n==="number"&&Number.isFinite(n);
const fmt = (x,n=0)=>finite(x)?x.toLocaleString("zh-CN",{minimumFractionDigits:n,maximumFractionDigits:n}):"—";
const pc = (x,signed=true,n=2)=>!finite(x)?"—":(signed&&x>0?"+":"")+fmt(x,n)+"%";
const color = x=>x>0?"up":x<0?"down":"";
const money = x=>finite(x)?Number(x.toFixed(4)).toString():"—";
const date = d=>d?String(d).replace(/^(\d{4})(\d\d)(\d\d)$/,"$1-$2-$3"):"—";
const compact = d=>date(d).slice(2).replaceAll("-","/");
const rangeLabel = (a,b)=>date(a)+" 至 "+date(b);
const mean = v=>v.length?v.reduce((a,b)=>a+b,0)/v.length:null;
const median = a=>{const v=a.slice().sort((x,y)=>x-y),n=v.length;return n?(v[(n-1)>>1]+v[n>>1])/2:null;};
const uniq = x=>[...new Set(x)];
const el = (text,cls="")=>`<span class="${cls}">${esc(text)}</span>`;
const dot = c=>`<i class="dot" style="--c:${c}"></i>`;
const delta = (r,n=2)=>el(pc(r,true,n),"num "+color(r));
const active = b=>b?" active":"";
const match = (text,q)=>String(q).trim().toLowerCase().split(/\s+/).every(s=>String(text).toLowerCase().includes(s));
const FILE_BASE = "../../";
const glyphs={
  search:'<circle cx="10.5" cy="10.5" r="6.8"/><path d="m16 16 5 5"/>',
  help:'<circle cx="12" cy="12" r="9"/><path d="M9 9a3 3 0 1 1 4 3c-1 .4-1 1-1 2m0 3v.1"/>',
  down:'<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
  compare:'<path d="M4 20V10h6v10zm10 0V4h6v16z"/>',
  arrow:'<path d="M4 12h15m-6-6 6 6-6 6"/>',
  link:'<path d="M10 5H4v15h15v-6M13 4h7v7M9 15 20 4"/>',
  x:'<path d="m6 6 12 12M18 6 6 18"/>',
  plus:'<path d="M12 5v14M5 12h14"/>',
  book:'<path d="M5 3h10l4 4v14H5zM9 11h6m-6 4h6M14 3v5h5"/>',
  info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.2"/>',
  copy:'<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 5V3H3v13h2"/>',
  more:'<path d="m9 5 7 7-7 7"/>',
  prev:'<path d="m15 5-7 7 7 7"/>',
  day:'<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18"/>',
  reset:'<path d="M3 10a9 9 0 1 1 2 8M3 4v6h6"/>',
  pin:'<path d="m9 4 11 11M8 6l-2 5-3 2 8 8 2-3 5-2M16 8l5-5"/>',
  list:'<path d="M9 6h12M9 12h12M9 18h12M3 6h1M3 12h1M3 18h1"/>'
};
const icon=(name,n=16)=>`<svg class="icon" width="${n}" height="${n}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">${glyphs[name]||""}</svg>`;
function btn(op,label,val="",cls="",attrs=""){
  return `<button type="button" data-do="${op}" data-v="${attr(val)}" class="${cls}" ${attrs}>${label}</button>`;
}
function opts(pairs,value){
  return pairs.map(([id,name])=>`<option value="${attr(id)}"${String(value)===String(id)?" selected":""}>${esc(name)}</option>`).join("");
}
function select(id,pairs,value,label,cls=""){
  return `<select id="${id}" class="${cls}" aria-label="${esc(label)}" title="${esc(label)}">${opts(pairs,value)}</select>`;
}
function badge(s){
  return el(s,"badge "+(["历史偏差","已撤回"].includes(s)?"red":/事后|未通过|试验|旧样本|小样本|压力|历史汇总/.test(s)?"amber":s==="标准回放"?"blue":""));
}
function groupNav(current,op="group",withAll=false){
  return `<div class="groups" aria-label="切换研究方向">${(withAll?[["","全部"],...Object.entries(directions)]:Object.entries(directions)).map(([k,v])=>btn(op,esc(v),k,active(current===k)+(k==="archive"?" historical":""),`aria-pressed="${current===k}"`)).join("")}</div>`;
}
const spin = t=>`<div class="loading" role="status"><span></span>${esc(t)}</div>`;
const empty = t=>`<div class="empty">${esc(t)}</div>`;
const cache = new Map();
function bytes(s){
  if(Uint8Array.fromBase64)return Uint8Array.fromBase64(s);
  const a=atob(s), u=new Uint8Array(a.length);
  for(let i=0;i<a.length;i++)u[i]=a.charCodeAt(i);
  return u;
}
async function unpack(id){
  if(cache.has(id))return cache.get(id);
  if(!compressed[id])throw new Error("找不到对应的内嵌记录");
  if(!window.DecompressionStream)throw new Error("本地解压不可用，请用新版 Edge 或 Chrome 打开本页。");
  const stream=new Blob([bytes(compressed[id])]).stream().pipeThrough(new DecompressionStream("gzip"));
  const result=JSON.parse(await new Response(stream).text());
  if(cache.size>=24)cache.delete(cache.keys().next().value);
  cache.set(id,result);
  return result;
}
let toastHandle, modalMode="", paintTick=0;
function toast(t){
  const box=$("#toast");box.textContent=t;box.hidden=false;
  clearTimeout(toastHandle);toastHandle=setTimeout(()=>{box.hidden=true;},3600);
}
function modal(title,content,mode=""){
  modalMode=mode;
  const box=$("#overlay"); box.className=mode;
  box.innerHTML=`<div class="top"><h2 id="dialog-title">${esc(title)}</h2>${btn("modal-close",icon("x"),"","bare","aria-label='关闭'")}</div>${content}`;
  if(!box.open)box.showModal();
}
function dismiss(){ $("#overlay").close();modalMode=""; }
function link(file,label){
  if(!file)return "";
  const href=FILE_BASE+file.split("/").map(encodeURIComponent).join("/");
  const caption=label||file;
  return /\.(md|html|csv|json|py|txt|jsonl)$/i.test(file)?
    `<a href="${attr(href)}" title="${attr(file)}" target="_blank" rel="noopener noreferrer">${esc(caption)} ${icon("link",13)}</a>`:
    `<span class="path">${esc(caption)}</span>`;
}
function showFiles(id){
  const item=byId.get(id)||tableMap.get(id);
  if(!item)return;
  modal("数据与方法",`<h3>${esc(item.title)}</h3><p class="muted">${esc(item.note)}</p>${!item.files.length?"<p>来源按行列出。点击具体行查看该条记录的原始文件。</p>":""}<div class="files">${item.files.map((f,i)=>`<div><small>${i+1}</small>${link(f)}${btn("copy-file",icon("copy"),f,"bare","aria-label='复制相对路径'")}</div>`).join("")}</div><p class="muted">路径相对项目根目录。大型行情缓存只列文件位置。页面不会执行链接中的脚本。</p>`);
}
function help(){
  modal("如何读这张看板",`<div class="guide">
    <h3>先确认样本和成交假设</h3>
    <p>线上系统仅运行 P01。策略研究关注概念角色与 P01 改进。概念角色的日线账户与盘中事件分开统计，回马枪、博主推荐、Codex 旧策略保留为对照。历史模拟不代表券商成交。2026 年已参与选参。</p>
    <h3>累计、胜率与回撤</h3>
    <p>收盘账户从区间前一日净值起算，含期末浮盈和闲置现金。最大回撤从区间初值 1 开始按高点计算。胜率仅统计卖出日在区间内、收益严格大于零的已结交易。笔均为同一批交易的算术平均。红色为盈利，绿色为亏损。</p>
    <p>H01 可切换补算的收盘盯市和原报告的平仓结算。日组合按退出日结算。事件研究按入场日筛选，只统计有完整退出结果的事件，日等权先按入场日取均值。事件没有复利或账户回撤。</p>
    <h3>区间与多方案对比</h3>
    <p>拖选曲线、点年份或填写日期可截取历史，持仓随原账户延续。核心票库的“重启”是从空仓独立回放。上证综指按收盘点位计算，仅作市场背景。比较自动取相交日期，保留各自费用，不进行跨口径排名。</p>
    <h3>数据更新</h3>
    <p>在项目根目录运行 <code>python -m research.dashboard</code> 读取本机结果。无需启动服务。大参数表从同目录的 packs 文件夹按需加载。</p>
    <div class="linkset">${link("research/dashboard/README.md","使用手册")}${link("docs/P01_TIMING.md","P01 时点")}${link("docs/RESEARCH_GOVERNANCE.md","研究约束")}</div>
  </div>`);
}
function csvCell(x){
  let t=String(x??"");
  if(typeof x==="string" && /^[\s\u0000]*[=+@-]/.test(t))t="'"+t;
  return '"'+t.replaceAll('"','""')+'"';
}
function download(name,headers,rows){
  const lines=[headers,...rows].map(row=>row.map(csvCell).join(","));
  const a=document.createElement("a");
  a.href=URL.createObjectURL(new Blob(["\ufeff",lines.join("\r\n")],{type:"text/csv;charset=utf-8"}));
  a.download=name.replace(/[\\/:*?"<>|]/g,"_")+".csv";
  document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
  toast("已导出 "+fmt(rows.length)+" 行");
}
function pages(total,page,op,size=15){
  const count=Math.max(1,Math.ceil(total/size));
  return `<div class="pager"><span>共 ${fmt(total)} 行</span><div>
    ${btn(op,"首页",0,"",page===0?"disabled":"")}
    ${btn(op,icon("prev",14),page-1,"",`aria-label="上一页" ${page===0?"disabled":""}`)}
    <b>${fmt(page+1)} / ${fmt(count)}</b>
    ${btn(op,icon("more",14),page+1,"",`aria-label="下一页" ${page+1>=count?"disabled":""}`)}
    ${btn(op,"末页",count-1,"",page+1>=count?"disabled":"")}</div></div>`;
}
function profileWords(p){
  return [directions[p.group],p.id,p.title,p.family,p.status,p.mode==="event"?"事件":"账户",p.start,p.end,...Object.values(p.rules)].join(" ");
}
function search(add=false){
  modal(add?"加入对比":"搜索方案与研究",`<div class="input-wrap">${icon("search")}<input id="quick" autocomplete="off" placeholder="输入策略名、方向、参数或代码文件名" aria-label="全局搜索"></div><div id="matches"></div>`,add?"add":"search");
  searchResults("");$("#quick").focus();
}
function searchResults(q){
  const adding=modalMode==="add";
  const valid=profiles.filter(p=>(!adding||((p.mode==="event")===(S.compareKind==="event")&&!S.choice.includes(p.id)))&&match(profileWords(p),q));
  if(!q)valid.sort((a,b)=>Number(Object.values(presets).includes(b.id))-Number(Object.values(presets).includes(a.id)));
  const grid=!adding&&q?dataTables.filter(t=>match(t.title+" "+t.id,q)).slice(0,5):[];
  const docs=!adding&&q?DB.catalog.filter(v=>match(v.join(" "),q)).slice(0,6):[];
  $("#matches").innerHTML=`<p class="muted">${adding?(S.compareKind==="event"?"仅展示其他事件研究":"仅展示其他账户与日组合"):"回放视图"} · ${valid.length} 项${valid.length>60?"，仅列前 60 项":""}</p>
  <div class="matches">${valid.slice(0,60).map(p=>btn(adding?"compare-add":"open",`<span>${esc(p.title)}<small>${esc(directions[p.group])} · ${esc(p.family)} · ${date(p.start)} 至 ${date(p.end)}</small></span>${badge(p.status)}`,p.id)).join("")}
  ${grid.map(t=>btn("grid-open",esc(t.title)+badge("参数表"),t.id)).join("")}
  ${docs.map(x=>link(x[3],x[2])).join("")}</div>`;
}

function cleanRange(){S.from=S.to="";S.tpage=0;S.tradeQ=S.result=S.tGroup="";}
function navigate(page,options={}){
  if($("#overlay").open)dismiss();
  const prev=S.page;
  if(prev!==page)cleanRange();
  S.page=page;
  if(page==="study"&&byId.has(options.id)){
    S.id=options.id;S.selected[byId.get(S.id).group]=S.id;
    cleanRange();S.settled=false;S.sort="entry";S.desc=true;
  }
  if(page==="compare"&&!S.choice.length)S.choice=["p01-standard","hmq-base","core-friday-sw-long","d02-verify-breadth-10"];
  if(page==="grids"&&options.table&&tableMap.has(options.table))S.table=options.table;
  if(options.dates){[S.from,S.to]=options.dates;S.settled=Boolean(options.settled);}
  if(page!=="grids")releaseGrid();
  if(page==="grids")resetGrid();
  if(page==="library"&&options.group!=null){S.libG=options.group;S.libQ="";S.libType="view";S.libPage=0;S.libraryStatus="";}
  paint(true,true);
}
function urlSync(push=false){
  let q=new URLSearchParams({page:S.page});
  if(S.page==="study"){
    q.set("id",S.id);if(S.settled)q.set("settled","1");
  }else if(S.page==="compare")q.set("list",S.choice.join(","));
  else if(S.page==="grids")q.set("table",S.table);
  else if(S.page==="library"){q.set("direction",S.libG);q.set("type",S.libType);}
  if(["study","compare"].includes(S.page)){
    if(S.from&&S.to){q.set("from",S.from);q.set("to",S.to);}
    const event=byId.get(S.page==="study"?S.id:S.choice[0])?.mode==="event";
    if(S.asof&&event)q.set("asof","1");
    if(!event&&S.chart==="values")q.set("metric","values");
    if(!event&&!S.index)q.set("benchmark","off");
  }
  const hash="#"+q.toString();
  try{if(location.hash!==hash)history[push?"pushState":"replaceState"](null,"",hash);}catch{}
}
function restore(){
  if($("#overlay").open)dismiss();
  cleanRange();
  S.libG=S.libQ=S.libraryStatus="";S.libType="view";S.libPage=0;
  const q=new URLSearchParams(location.hash.slice(1));
  S.chart=q.get("metric")==="values"?"values":"total";
  S.asof=q.get("asof")==="1";S.index=q.get("benchmark")!=="off";
  S.page=Object.hasOwn(tabs,q.get("page"))?q.get("page"):(q.has("id")?"study":"home");
  S.id=byId.has(q.get("id"))?q.get("id"):presets.p01;
  S.selected[byId.get(S.id).group]=S.id;
  S.settled=q.get("settled")==="1"&&byId.get(S.id).hasRealized;
  if(tableMap.has(q.get("table")))S.table=q.get("table");
  if(Object.hasOwn(directions,q.get("direction")))S.libG=q.get("direction");
  if(["view","table","docs","code","reports","retired"].includes(q.get("type")))S.libType=q.get("type");
  if(S.page==="compare"){
    const ids=uniq((q.get("list")||"").split(",")).filter(k=>byId.has(k));
    S.compareKind=byId.get(ids[0])?.mode==="event"?"event":"account";
    S.choice=ids.filter(k=>(byId.get(k).mode==="event")===(S.compareKind==="event")).slice(0,5);
    if(!S.choice.length)S.choice=["p01-standard","hmq-base","core-friday-sw-long"];
  }
  if([q.get("from"),q.get("to")].every(x=>/^\d{8}$/.test(x))&&q.get("from")<=q.get("to")){
    S.from=q.get("from");S.to=q.get("to");
  }
}
function fatal(e){
  console.error(e);
  $("#workspace").innerHTML=`<div class="card error"><h2>读取失败</h2><p>${esc(e.message||e)}</p>
    <p>请确认看板与同目录 packs 文件夹完整，并用较新的 Edge 或 Chrome 打开。</p>${btn("home","回到项目总览")}</div>`;
}
async function paint(top=false,push=false){
  const seq=++paintTick;
  urlSync(push);
  $("#nav").innerHTML=Object.entries(tabs).map(([id,t])=>btn("page",t,id,active(S.page===id),S.page===id?'aria-current="page"':"")).join("");
  document.title=(S.page==="study"?byId.get(S.id).title:tabs[S.page])+" · 全项目回测看板";
  try{
    if(S.page==="study"||S.page==="compare")await paintStudies(seq);
    else if(S.page==="home"){await overview(seq);streamlineHome();}
    else if(S.page==="grids")await paintGrid(seq);
    else if(S.page==="live")livePage();
    else library();
    if(top&&seq===paintTick)window.scrollTo({top:0,behavior:"instant"});
  }catch(e){if(seq===paintTick)fatal(e);}
}
function handleClick(e){
  const node=e.target.closest("[data-do]");
  if(!node||node.disabled)return;
  const op=node.dataset.do,v=node.dataset.v;
  e.preventDefault();
  if(op==="page")navigate(v);
  else if(op==="overview-group")navigate("study",{id:presets[v]});
  else if(op==="home")navigate("home");
  else if(op==="open")navigate("study",{id:v});
  else if(op==="group")navigate("study",{id:S.selected[v]});
  else if(op==="grid-open")navigate("grids",{table:v});
  else if(op==="lib-open")navigate("library",{group:v});
  else if(op==="help")help();
  else if(op==="files")showFiles(v);
  else if(op==="copy-file")navigator.clipboard.writeText(v).then(()=>toast("已复制相对路径")).catch(()=>toast(v));
  else if(op==="modal-close")dismiss();
  else if(op==="search")search();
  else if(op.startsWith("grid-")||op.startsWith("lib-"))gridAction(op,v,node);
  else if(op.startsWith("peer"))peerAction(op,v);
  else studyAction(op,v,node);
}
function boot(){
  $("#search-trigger").insertAdjacentHTML("afterbegin",icon("search",17));
  $("#help-trigger").insertAdjacentHTML("afterbegin",icon("help",17));
  $("#footer").innerHTML=`<span>${dot("#168775")} 本机研究快照 · 行情最晚 ${date(DB.through)} · 生成于 ${DB.created}（上海）</span><div class="row">${btn("help","统计口径","","text")}${link("research/dashboard/README.md","使用说明")}<a href="manifest.json" target="_blank" rel="noopener">数据清单 ${icon("link",13)}</a></div>`;
  document.addEventListener("click",e=>{try{handleClick(e);}catch(err){fatal(err);}});
  document.addEventListener("change",e=>{
    if(e.target.id==="quick")return;
    if(e.target.classList.contains("peer-check")){changePeer(e.target);return;}
    if(e.target.id.startsWith("trial-")){renderTrial().catch(fatal);return;}
    if(e.target.id.startsWith("home-")){setFeatured(e.target);return;}
    if(["grids","library"].includes(S.page))gridChange(e.target);
    else studyChange(e.target);
  });
  document.addEventListener("input",e=>{
    if(e.target.id==="quick")searchResults(e.target.value);
    else if(["grids","library"].includes(S.page))gridInput(e.target);
    else if(e.target.id==="trade-q"){S.tradeQ=e.target.value;S.tpage=0;tradeBody();}
  });
  $("#overlay").addEventListener("click",e=>{if(e.target===$("#overlay")){const r=e.target.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dismiss();}});
  document.addEventListener("keydown",e=>{
    if(e.key==="/"&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&!$("#overlay").open&&!/INPUT|SELECT|TEXTAREA/.test(e.target.tagName)){e.preventDefault();search();}
    if(e.key==="Enter"&&e.target.id==="quick")$("#matches button")?.click();
  });
  let timer;
  addEventListener("resize",()=>{clearTimeout(timer);timer=setTimeout(()=>{if($("#plot"))drawPlot();},110);});
  addEventListener("hashchange",()=>{restore();if(S.page!=="grids")releaseGrid();else resetGrid();paint(true);});
  restore();paint();
}
