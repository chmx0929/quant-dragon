let G={},wkr=null,loader=null,workerUrl="",debounce,libItems=[];
const gridSize=20;
function releaseGrid(){
  clearTimeout(debounce);
  if(wkr)wkr.terminate();
  if(loader)loader.remove();
  if(workerUrl)URL.revokeObjectURL(workerUrl);
  wkr=loader=null;workerUrl="";G={};
}
function resetGrid(){
  releaseGrid();
  G={key:S.table,seq:0,q:"",page:0,sort:-1,desc:true,equals:{},ranges:[["","",""]],rows:[],total:0,loaded:false};
}
function gridHead(t){
  const tables=dataTables.filter(k=>k.group===t.group);
  return `<div class="top section-title"><div><h1>参数实验</h1><p class="muted">查询已回测的组合 · 选择参数定位原始结果</p></div>
    ${btn("lib-open",icon("list")+" 研究索引",t.group)}</div>
    ${groupNav(t.group,"grid-group")}
    <div class="card grid-intro"><div class="top"><div class="row">
    ${select("grid-table",tables.map(v=>[v.id,(v.large?"大表 · ":"")+v.title+"  ("+fmt(v.count)+")"]),t.id,"参数表","table-select")}
    ${badge(t.large?"按需读取":"内嵌数据")}</div>
    <div class="row">${btn("files",icon("book")+" 原表与方法",t.id,"text")}</div></div>
    <p class="muted">${esc(t.note)}</p>
    ${DB.packs.some(x=>x.group===t.group)?`<div class="pack-links row"><small>大参数表</small>${DB.packs.filter(x=>x.group===t.group).map(x=>btn("grid-open",esc(x.title)+" · "+fmt(x.count),x.key,"pill"+active(t.id===x.key))).join("")}</div>`:""}</div>`;
}
function gridInfo(t){
  return `<section class="card grid-card"><div id="grid-controls"></div><div id="grid-data">${t.large?
    `<div class="callout"><b>${esc(t.title)} · ${fmt(t.count)} 行</b><p>从本地 packs 文件夹读取 ${fmt(t.bytes/1048576,1)} MiB。仅在浏览器内筛选，切换表格后释放数据。</p>${btn("grid-load","加载完整参数表 "+icon("arrow"),t.id,"primary")}</div>`:spin("读取参数表…")}</div></section>`;
}
async function paintGrid(seq){
  const t=tableMap.get(S.table);
  if(G.key!==S.table)resetGrid();
  $("#workspace").innerHTML=gridHead(t)+gridInfo(t);
  G.t=t;
  if(t.large){
    G.cols=t.columns.map(c=>c.name);
    G.cats=t.columns.flatMap((c,i)=>c.values?[[i,c.values]]:[]);
    G.nums=t.columns.flatMap((c,i)=>c.values?[]:[[i,c.name]]);
    return;
  }
  const details=await unpack(t.id);
  if(seq!==paintTick)return;
  G.data=details;G.loaded=true;G.cols=t.columns;
  G.cats=[];G.nums=[];
  for(let j=0;j<t.columns.length;j++){
    const vals=details.rows.map(r=>r[j]).filter(v=>v!=null);
    const options=uniq(vals);
    if(!options.length)continue;
    const numeric=vals.every(v=>typeof v==="number");
    if(numeric)G.nums.push([j,t.columns[j]]);
    if(options.length>=2&&options.length<=100&&(!numeric||(t.id==="role-local"&&j<4)||(!t.columns[j].includes("%")&&options.length<=24))&&
        Math.max(...options.map(v=>String(v).length))<66)G.cats.push([j,options]);
  }
  gridFilters();requestGrid();
}
function gridFilters(){
  const choices=G.cats.map(([j,values])=>`<label><span>${esc(G.cols[j])}</span>${select("eq-"+j,[["","全部取值"],...values.map((v,i)=>[i,String(v)])],G.equals[j]??"",G.cols[j],"equals")}</label>`);
  const multiple=choices.length>6;
  const filters=`<div class="filters-grid">${choices.join("")}</div>`;
  $("#grid-controls").innerHTML=`<div class="top"><h2>${esc(G.t.title)}</h2><div class="row">
    ${btn("grid-reset",icon("reset",15)+" 清空条件","","text")}${btn("grid-export",icon("down",15)+" 导出结果","","text")}</div></div>
    <div class="filter-tools"><label class="input-wrap">${icon("search",16)}<input aria-label="参数关键词" id="grid-q" type="search" placeholder="${G.t.large?"搜索参数值，可用空格组合":"搜索字段值，可用空格组合"}" value="${attr(G.q)}"></label>
    <div class="row">${select("grid-sort",[[-1,"按原始顺序"],...G.cols.map((l,i)=>[i,l])],G.sort,"排序列")}
    ${btn("grid-order",G.desc?"降序 ↓":"升序 ↑","","",G.sort<0?"disabled":"")}</div></div>
    ${multiple&&!G.t.large&&!["qualified","single_axis","wave_neighbors","wait_accounts","annual_reset","dimensions"].includes(G.t.id)?`<details class="more-filters"><summary>分类条件（${choices.length}）</summary>${filters}</details>`:filters}
    <div id="grid-ranges"></div>
    ${["core-all","joint-all"].includes(G.key)?`<div class="row"><small>极高胜率可能只来自少量样本，请同时看两个行业来源的已结笔数。</small>${btn("grid-sample","两源各 ≥ 30 笔","","pill")}</div>`:""}
    <div class="top query-line"><small>按原表单位录入，百分数列填 50 即 50%。空值不参与范围过滤。</small><span id="query-progress" role="status"></span></div>`;
  filterRanges();
}
function filterRanges(){
  if(!G.nums.length)return;
  $("#grid-ranges").innerHTML=G.ranges.map(([field,lo,hi],i)=>`<div class="row range-filter">
    ${select("num-"+i,[["","数值条件"],...G.nums],field,"数值条件 "+(i+1),"number")}
    <div class="row"><input class="low" id="low-${i}" type="number" step="any" aria-label="下限 ${i+1}" value="${attr(lo)}" placeholder="最小值"><span>至</span>
    <input class="high" id="high-${i}" type="number" step="any" aria-label="上限 ${i+1}" value="${attr(hi)}" placeholder="最大值"></div>
    ${G.ranges.length>1?btn("grid-del",icon("x",15),i,"bare","aria-label='删除条件'"):""}
    ${i===G.ranges.length-1?btn("grid-more",icon("plus",15)+" 增加条件","","text"):""}</div>`).join("");
}
function requestGrid(requery=true){
  if(!G.loaded)return;
  if(requery)G.page=0;
  const seq=++G.seq;
  if(G.t.large){
    $("#query-progress").textContent="正在计算…";
    wkr.postMessage({action:requery?"query":"page",seq,q:G.q,equals:G.equals,ranges:G.ranges,
                     sort:G.sort,desc:G.desc,start:G.page*gridSize,size:gridSize});return;
  }
  if(requery){
    const eqs=Object.entries(G.equals).filter(([,v])=>v!=="").map(([k,v])=>[+k,G.cats.find(([idx])=>idx===+k)[1][+v]]);
    G.indices=[];
    for(let i=0;i<G.data.rows.length;i++){
      const row=G.data.rows[i];
      if(eqs.some(([idx,v])=>row[idx]!==v))continue;
      if(G.ranges.some(([j,min,max])=>j!==""&&(min!==""||max!=="")&&(!finite(row[j])||(min!==""&&row[j]<+min)||(max!==""&&row[j]>+max))))continue;
      if(G.q&&!match(row.join(" "),G.q))continue;
      G.indices.push(i);
    }
    if(G.sort>=0)G.indices.sort((i,j)=>{
      const a=G.data.rows[i][G.sort],b=G.data.rows[j][G.sort];
      if(a==null)return b==null?0:1;
      if(b==null)return -1;
      return (SgCompare(a,b))*(G.desc?-1:1);
    });
  }
  G.total=G.indices.length;
  G.begin=G.page*gridSize;G.ix=G.indices.slice(G.begin,G.begin+gridSize);
  G.rows=G.ix.map(i=>G.data.rows[i]);gridBody();
}
function SgCompare(a,b){return finite(a)&&finite(b)?a-b:String(a).localeCompare(String(b),"zh",{numeric:true});}
function cell(v,h){
  if(v==null)return '<span class="faint">—</span>';
  const percentage=h.endsWith("%");
  const returns=/累计|笔均|年化|收益|日均|均值|日等权|去最佳日|^20\d\d%/.test(h)&&!h.includes("率");
  if(finite(v)){
    if(returns&&percentage)return delta(v,3);
    return esc(fmt(v,Number.isInteger(v)?0:percentage?3:4)+(percentage?"%":""));
  }
  return esc(v);
}
function gridBody(){
  const scroll=$("#grid-data .scroll")?.scrollLeft||0;
  $("#query-progress").innerHTML=`<b>${fmt(G.total)}</b> / ${fmt(G.t.count)} 行 · 点击表头排序或行号查看全行`;
  // 展示时把样本数和收益放在一处。筛选、导出及原表详情始终使用原列序。
  const first=["core-all","joint-all"].includes(G.key)?["收盘信号日","范围","历史筛选","申万已结","申万胜率%","申万累计%","申万回撤%","细分已结","细分胜率%","细分累计%","细分回撤%","较低胜率%","较低累计%","较大回撤%"]:[];
  const order=uniq([...first.map(name=>G.cols.indexOf(name)).filter(i=>i>=0),...G.cols.keys()]);
  const columns=order.map(i=>`<th>${btn("grid-sort",esc(G.cols[i])+(G.sort===i?G.desc?" ↓":" ↑":""),i,"th")}</th>`).join("");
  const rows=G.rows.map((r,i)=>{
    const detail=G.data?.ids?.[G.ix?.[i]];
    return `<tr class="clickable" data-do="grid-detail" data-v="${i}"><td>${btn("grid-detail",fmt(G.begin+i+1),i,"text")}
      ${detail?btn("open","回放",detail,"mini"):""}</td>${order.map(j=>`<td title="${attr(r[j])}">${cell(r[j],G.cols[j])}</td>`).join("")}</tr>`;
  });
  $("#grid-data").innerHTML=G.total?
    `<div class="scroll table-full"><table><thead><tr><th>#</th>${columns}</tr></thead><tbody>${rows.join("")}</tbody></table></div>${pages(G.total,G.page,"grid-page",gridSize)}`:empty("没有满足全部条件的记录。可清空筛选后重新选择。");
  if($("#grid-data .scroll"))$("#grid-data .scroll").scrollLeft=scroll;
}
function gridDetail(i){
  const id=G.data?.ids?.[G.ix?.[i]],source=G.data?.sources?.[G.ix?.[i]];
  modal(G.t.title+" · "+fmt(G.begin+i+1),`<div class="row modal-toolbar">
     ${id?btn("open","查看对应方案 "+icon("arrow"),id,"primary"):""}
     ${source?link(source,"查看原表"):btn("files","查看来源",G.key,"text")}
     ${btn("grid-export-row",icon("down",15)+" 导出本行",i,"text")}</div>
     <dl class="grid-info">${G.cols.map((name,j)=>`<dt>${esc(name)}</dt><dd>${cell(G.rows[i][j],name)}</dd>`).join("")}</dl>`);
}
function gridError(msg){
  if($("#grid-data"))$("#grid-data").innerHTML=`<div class="empty">${esc(msg)}<p>请检查同目录的 packs 文件夹并重新加载。</p>${btn("grid-open","重试",S.table)}</div>`;
}
function QDColumn(name,index,encoded){
  if(wkr&&name===G.t?.name)wkr.postMessage({action:"column",index,encoded});
}
function loadPack(){
  const t=G.t;
  if(wkr||!t.large)return;
  $("#grid-data").innerHTML=spin("正在读取完整参数文件…");
  const src=$("#query-worker").textContent;
  workerUrl=URL.createObjectURL(new Blob([src],{type:"text/javascript"}));
  const worker=wkr=new Worker(workerUrl);
  worker.onmessage=e=>{
    if(wkr!==worker)return;
    const m=e.data;
    if(m.type==="progress")$("#grid-data").innerHTML=spin("本地解压与校验 "+m.i+" / "+t.columns.length+" 列…");
    else if(m.type==="ready"){G.loaded=true;gridFilters();requestGrid();}
    else if(m.type==="error")gridError(m.msg);
    else if(m.type==="result"&&m.seq===G.seq){
      G.rows=m.rows;G.total=m.total;G.begin=m.start;G.done=m.seq;gridBody();
    }else if(m.type==="download"&&m.seq===G.seq&&G.resolve){
      G.resolve(m.rows);G.resolve=null;
    }
  };
  worker.onerror=e=>{if(wkr===worker)gridError(e.message);};
  worker.postMessage({action:"init",info:t});
  loader=document.createElement("script");
  loader.src="packs/"+t.name+".js";
  loader.onerror=()=>{if(wkr===worker)gridError("未能打开离线参数文件。");};
  document.head.append(loader);
}
function changeSort(i,reverse=false){
  G.desc=reverse||G.sort===i?!G.desc:true;
  G.sort=i;
  $("#grid-sort").value=String(i);
  const node=$("[data-do='grid-order']");node.disabled=i<0;node.textContent=G.desc?"降序 ↓":"升序 ↑";
  requestGrid();
}
async function gridExport(){
  if(!G.loaded||!G.total)return toast("当前没有数据");
  if(!G.t.large){
    const source=G.data.sources;
    const header=source?[...G.cols,"原始文件"]:G.cols;
    download(G.t.title,header,G.indices.map(i=>source?[...G.data.rows[i],source[i]]:G.data.rows[i]));return;
  }
  if(G.done!==G.seq||G.exporting)return toast("请等待当前查询完成");
  const fetchRows=(start,size)=>new Promise(resolve=>{G.resolve=resolve;wkr.postMessage({action:"download",seq:G.seq,start,size});});
  if(G.total<=20000){
    G.exporting=true;
    try{const rows=await fetchRows(0,G.total);download(G.t.title,G.cols,rows);}finally{G.exporting=false;}
    return;
  }
  if(!window.showSaveFilePicker){download(G.t.title+"_当前页",G.cols,G.rows);toast("浏览器不支持大文件写入，已导出当前页。筛至 2 万行以内可直接导出。");return;}
  const state=G;
  let file;
  try{
    const handle=await showSaveFilePicker({suggestedName:G.t.title+".csv",types:[{description:"CSV",accept:{"text/csv":[".csv"]}}]});
    file=await handle.createWritable();
    G.exporting=true;
    modal("导出完整筛选结果",'<p id="exporting">正在写入所选文件…</p><p>导出时请保持当前页面打开。关闭此窗口将取消导出。</p>',"export");
    await file.write("\ufeff"+G.cols.map(csvCell).join(",")+"\r\n");
    for(let i=0;i<G.total;i+=4000){
      if(state!==G||!$("#overlay").open||!$("#exporting"))throw Error("导出已取消");
      $("#exporting").textContent=fmt(i)+" / "+fmt(G.total)+" 行";
      const batch=await fetchRows(i,4000);
      await file.write(batch.map(row=>row.map(csvCell).join(",")).join("\r\n")+"\r\n");
    }
    await file.close();dismiss();toast("导出完成");
  }catch(err){
    if(file)await file.abort().catch(()=>{});
    if(err.name!=="AbortError")toast(err.message);
  }finally{state.exporting=false;}
}

const libTypes={view:"回放视图",table:"参数表",docs:"研究说明",code:"代码索引",reports:"历史报告",retired:"已撤回"};
function library(){
  $("#workspace").innerHTML=`<div class="top section-title"><div><h1>研究索引</h1>
    <p class="muted">线上系统与策略研究 · ${fmt(profiles.length)} 个回放视图 · ${fmt(dataTables.length)} 张参数表</p></div>
    ${btn("help",icon("help")+" 统计口径")}</div>${groupNav(S.libG,"lib-group",true)}
    <section class="card lib"><div class="top"><div class="seg lib-types">
      ${Object.entries(libTypes).map(([k,l])=>btn("lib-type",l,k,active(S.libType===k))).join("")}
    </div><div class="row">${btn("lib-export",icon("down",15)+" 导出索引","","text")}</div></div>
    <div class="row filters"><label class="input-wrap">${icon("search",15)}<input type="search" id="lib-q" aria-label="搜索研究索引" placeholder="策略、参数、文件或方法" value="${attr(S.libQ)}"></label>
    ${S.libType==="view"?select("lib-status",[["","全部状态"],...uniq(profiles.map(p=>p.status)).map(v=>[v,v])],S.libraryStatus,"状态"):""}
    <small id="lib-count"></small></div>
    <p class="muted">${({view:"同一方案的不同费用、窗口和来源单独计数。账户展示累计收益，事件展示笔均收益。",table:"回放原始试验中已经计算的组合。大表在本地按需加载。",docs:"历史结论按写作当时的版本理解，当前规则以配置及实现为准。",code:"代码链接仅供阅读。部分旧脚本内含写入或外部调用，不能仅凭索引判断是否可直接执行。",reports:"源报告有不同的范围和收益单位。未生成虚构的逐日曲线。",retired:"因时点、复权或成交模型问题撤回的记录仅保留原因及替代说明。"})[S.libType]}</p>
    <div id="lib-data"></div></section>`;
  libraryBody();
}
function libraryBody(){
  const type=S.libType,filter=g=>!S.libG||S.libG===g;
  const v=type==="view",t=type==="table",size=20;
  libItems=v?profiles.filter(p=>filter(p.group)&&(!S.libraryStatus||S.libraryStatus===p.status)&&match(profileWords(p)+" "+p.files.join(" "),S.libQ)):
    t?dataTables.filter(p=>filter(p.group)&&match(p.title+" "+p.id+" "+p.note,S.libQ)):
    DB.catalog.filter(p=>filter(p[0])&&p[1]===libTypes[type]&&match(p.join(" "),S.libQ));
  S.libPage=Math.max(0,Math.min(S.libPage,Math.ceil(libItems.length/size)-1));
  $("#lib-count").textContent=fmt(libItems.length)+" 项";
  const cols=v?["方案","方向","状态","方式","原区间","胜率","已结","账户累计","事件笔均","最大回撤"]:
    t?["试验","方向","数据","行数","原表"]:["研究或脚本","方向","说明"];
  const row=p=>v?`<tr class="clickable" data-do="open" data-v="${attr(p.id)}"><td>${btn("open",esc(p.title),p.id,"text")}</td>
    <td>${directions[p.group]}</td><td>${badge(p.status)}</td><td>${DB.modes[p.mode]}</td><td>${compact(p.start)} – ${compact(p.end)}</td>
    <td>${pc(p.metrics.win,false)}</td><td>${fmt(p.metrics.n)}</td><td>${delta(p.metrics.total)}</td>
    <td>${p.mode==="event"?delta(p.metrics.mean,3):"—"}</td><td>${pc(p.metrics.dd,false)}</td></tr>`:
    t?`<tr><td>${btn("grid-open",esc(p.title),p.id,"text")}</td><td>${directions[p.group]}</td><td>${p.large?"本地数据包":"内嵌"}</td>
      <td>${fmt(p.count)}</td><td>${p.files.length?btn("files","来源",p.id,"text"):"逐行列示"}</td></tr>`:
    `<tr><td>${link(p[3],p[2])}<small>${esc(p[3])}</small></td><td>${directions[p[0]]}</td><td class="description">${esc(p[4]||"查看原文")}</td></tr>`;
  $("#lib-data").innerHTML=libItems.length?
    `<div class="scroll index-scroll"><table><thead><tr>${cols.map(h=>`<th>${h}</th>`).join("")}</tr></thead>
    <tbody>${libItems.slice(S.libPage*size,(S.libPage+1)*size).map(row).join("")}</tbody></table></div>${pages(libItems.length,S.libPage,"lib-page",size)}`:
    empty("没有匹配的项目，请调整方向、分类或关键词。");
}
function libraryExport(){
  const v=S.libType==="view",t=S.libType==="table";
  download("研究索引_"+libTypes[S.libType],
    v?["方案","方向","状态","方式","起日","止日","胜率%","已结","账户累计%","笔均%","最大回撤%","费用","来源"]:
    t?["表名","方向","行数","方法"]:["方向","类别","标题","文件","说明"],
    libItems.map(p=>v?[p.title,directions[p.group],p.status,DB.modes[p.mode],p.start,p.end,p.metrics.win,p.metrics.n,p.metrics.total,p.metrics.mean,p.metrics.dd,p.cost,p.files[0]]:
      t?[p.title,directions[p.group],p.count,p.note]:[directions[p[0]],...p.slice(1,5)]));
}
function gridAction(op,v,node){
  if(op==="lib-export")return libraryExport();
  if(op.startsWith("lib-")){
    if(op==="lib-type"){S.libType=v;S.libPage=0;S.libQ="";S.libraryStatus="";}
    if(op==="lib-group"){S.libG=v;S.libPage=0;S.libraryStatus="";}
    if(op==="lib-page")S.libPage=+v;
    paint(true);return;
  }
  if(op==="grid-group")navigate("grids",{table:starts[v]});
  else if(op==="grid-load")loadPack();
  else if(op==="grid-sort")changeSort(+v);
  else if(op==="grid-order")changeSort(G.sort,true);
  else if(op==="grid-page"){G.page=+v;requestGrid(false);$("#grid-data").scrollIntoView({block:"start"});}
  else if(op==="grid-reset"){
    G.q="";G.equals={};G.sort=-1;G.desc=true;G.ranges=[["","",""]];gridFilters();requestGrid();
  }else if(op==="grid-sample"){
    G.ranges=G.ranges.filter(([key])=>key!=="");
    for(const h of ["申万已结","细分已结"]){
      const key=String(G.cols.indexOf(h));
      const range=G.ranges.find(r=>r[0]===key);
      if(range)range[1]=String(Math.max(30,+range[1]));
      else G.ranges.push([key,"30",""]);
    }
    filterRanges();requestGrid();
  }else if(op==="grid-more"){G.ranges.push(["","",""]);filterRanges();}
  else if(op==="grid-del"){G.ranges.splice(+v,1);filterRanges();requestGrid();}
  else if(op==="grid-export")gridExport().catch(e=>toast(e.message));
  else if(op==="grid-detail")gridDetail(+v);
  else if(op==="grid-export-row")download(G.t.title+"_"+(G.begin+(+v)+1),G.cols,[G.rows[+v]]);
}
function gridChange(node){
  if(node.id==="grid-table")navigate("grids",{table:node.value});
  else if(node.id==="lib-status"){S.libraryStatus=node.value;S.libPage=0;libraryBody();}
  else if(node.id==="grid-sort")changeSort(+node.value);
  else if(node.id.startsWith("eq-")){G.equals[node.id.slice(3)]=node.value;requestGrid();}
  else if(node.id.startsWith("num-")){G.ranges[+node.id.split("-")[1]][0]=node.value;requestGrid();}
}
function gridInput(node){
  if(node.id==="lib-q"){S.libQ=node.value;S.libPage=0;libraryBody();return;}
  if(node.id==="grid-q")G.q=node.value;
  else if(node.classList.contains("low")||node.classList.contains("high")){
    const i=+node.id.split("-")[1];G.ranges[i][node.id.startsWith("low")?1:2]=node.value;
  }else return;
  clearTimeout(debounce);debounce=setTimeout(()=>requestGrid(),G.t.large?230:80);
}
