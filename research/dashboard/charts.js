// 只在用户选择的可见交易日作图。空仓日期沿用实际账户权益，事件日之间不补零收益。
function plotting(){
  const {summarized:ms,dates,compare,event}=current;
  if(!event){
    let curves=ms.map((m,i)=>({name:compare?m.p.title:"策略",color:colors[i],...m.line,mode:m.mode}));
    if(S.index){
      const j=position(indexDays,dates[0]);
      const base=DB.index[Math.max(0,j-1)][1];
      const values=dates.map(d=>indexPrices.get(d)/base);
      curves.push({name:"上证综指",type:"index",color:"#8797ab",mode:"nav",values,total:values.map(y=>100*(y-1))});
    }
    return {labels:dates,series:curves};
  }
  const bucket=!compare?d=>d:dates.length>480?d=>d.slice(0,4)+"Q"+Math.ceil(Number(d.slice(4,6))/3):
    dates.length>60?d=>d.slice(0,6):d=>d;
  const groups=ms.map(m=>{
    const g=new Map();
    for(const [d,returns] of m.grouped){
      const key=bucket(d);
      if(!g.has(key))g.set(key,{days:[],n:0});
      const row=g.get(key);row.days.push(mean(returns));row.n+=returns.length;
    }
    return g;
  });
  const labels=uniq(groups.flatMap(g=>[...g.keys()])).sort();
  const series=groups.map((g,i)=>({
    name:compare?shortTitle(ms[i].p):"入场日均值",color:colors[i],
    total:labels.map(d=>g.has(d)?mean(g.get(d).days):null),
    sizes:labels.map(d=>g.get(d)?.n||0),
  }));
  return {series,labels};
}
function chartCard(){
  const {event,compare,main,dates,from,to,a,b}=current;
  const title=event?(compare?"分期事件表现":"入场日收益分布"):compare?"同期表现":"净值与回撤";
  const actions=event?`<label class="check"><input id="event-asof" type="checkbox" ${S.asof?"checked":""}>仅计截至期末已结</label>`:
    `<label class="check"><input id="benchmark" type="checkbox" ${S.index?"checked":""}>上证综指</label>
    <div class="seg">${btn("metric","累计","total",active(S.chart==="total"))}${btn("metric","净值","values",active(S.chart==="values"))}</div>`;
  const repeated=!compare&&main.p.hasRealized;
  let note=event?(S.asof?"仅统计区间内入场且期末前已结的事件。":"按入场日归属，跟踪至实际退出日，可能跨过所选期末。"):"区间延续原持仓，点曲线查看当天记录。";
  if(event)note+=" 点击柱形查看已结事件。";
  if(!event&&a===from&&b===to&&!compare)note="点曲线查看当天记录，拖选缩放，方向键逐日查看。";
  if(!event&&compare)note="取共同日期，保留原费用和仓位。点击曲线对照当天记录。";
  return `<section class="card chart-card">
    <div class="top"><div class="row"><h2>${title}</h2><small>${fmt(dates.length)} 个交易日</small></div>
    <div class="row">${actions}
    ${btn("export-curve",icon("down",16),"","icon-square","aria-label='导出图表数据' title='导出图表数据 CSV'")}</div></div>
    ${timeControls()}
    <div id="legend" class="legend"></div>
    <div id="plot"></div>
    <div class="chart-after">${repeated?`<div class="seg">${btn("settle","收盘盯市","daily",active(!S.settled))}${btn("settle","原平仓点","realized",active(S.settled))}</div>`:""}
      <small>${esc(note)}</small>
      ${!compare&&!event?btn("details",icon("list",15)+(main.p.aggregate?" 分年结果":" 逐笔明细"),"","text"):""}</div>
  </section>`;
}
function scaleBounds(xs,basis=0){
  let min=basis,max=basis;
  for(const v of xs)if(finite(v)){min=Math.min(min,v);max=Math.max(max,v);}
  if(max===min){max+=1;min-=basis?0:1;}
  const margin=(max-min)*.06;
  const lo=min-margin,hi=max+margin;
  const abs=(hi-lo)/4,unit=Math.pow(10,Math.floor(Math.log10(abs)));
  const step=([1,1.5,2,2.5,3,4,5,6,8,10].find(x=>x*unit>=abs)||10)*unit;
  const ticks=[];for(let k=Math.ceil(lo/step);k<=Math.floor(hi/step);k++)ticks.push(k*step);
  return {lo,hi,ticks,step};
}
const fixed1=n=>Number(n.toFixed(2));
function drawPlot(){
  const box=$("#plot");
  if(!box||!current||current.empty)return;
  const {event,compare}=current, {series,labels}=plotting();
  if(!labels.length){
    box.innerHTML=empty("该区间没有可统计的已结事件");$("#legend").innerHTML="";return;
  }
  const val=event?"total":S.chart,base=val==="total"?0:1;
  const n=labels.length,w=Math.max(240,box.clientWidth||740),small=w<510;
  const h=small?275:compare?360:286;
  const left=small?51:64,right=w-13,top=10,bottom=h-28,mid=Math.floor(h*.608),start=mid+28;
  const dx=(right-left)/Math.max(1,event?n:n-1);
  const x=i=>fixed1(n===1?(right+left)/2:left+dx*(event?i+.5:i));
  const bounds=scaleBounds(series.flatMap(s=>s[val]),base);
  const y=v=>fixed1(mid-((v-bounds.lo)/(bounds.hi-bounds.lo))*(mid-top));
  const groupSize=event?Math.min(54,dx*.81):0,barWidth=groupSize/series.length;
  const below=event?Math.max(1,...series.flatMap(s=>s.sizes)):Math.max(.01,...series.flatMap(s=>s.dd||[]).map(d=>-d));
  const yd=v=>fixed1(event?bottom-(bottom-start)*(v/below):start+(bottom-start)*(-v/below));
  const g=[];
  const title=(a,i)=>a.name.length>(small?11:20)?a.name.slice(0,small?11:20)+"…":a.name;
  const labelAt=i=>labels[i].length===8?date(labels[i]):labels[i].length===6&&!labels[i].includes("Q")?labels[i].slice(0,4)+"-"+labels[i].slice(4):labels[i];
  const printValue=v=>val==="values"?fmt(v,3):pc(v,true,event?3:2);
  const legend=$("#legend");
  legend.innerHTML=event?(compare?series.map((s,i)=>`<span>${dot(s.color)}${esc(title(s,i))}</span>`).join(""):"<span>"+dot("#cc6152")+"盈利日</span><span>"+dot("#188a76")+"亏损日</span>")+
    `<span class="muted">${fmt(n)} ${compare?"个有效区段 · 按入场日等权":"个有已结事件的入场日"}</span>`:
    series.map((s,i)=>`<span title="${esc(s.name)}">${dot(s.color)}${esc(title(s,i))} <b style="color:${s.color}">${printValue(s[val].at(-1))}</b></span>`).join("");
  const rect=(xx,yy,ww,hh,fill,other="")=>`<rect x="${fixed1(xx)}" y="${fixed1(yy)}" width="${fixed1(Math.max(0,ww))}" height="${fixed1(Math.max(0,hh))}" fill="${fill}" ${other}/>`;
  const line=(xx,xx2,yy,yy2,c="#e5ecf2",o="")=>`<line x1="${xx}" x2="${xx2}" y1="${yy}" y2="${yy2}" stroke="${c}" ${o}/>`;
  const textAt=(xx,yy,t,anchor="end")=>`<text x="${xx}" y="${yy}" text-anchor="${anchor}">${esc(t)}</text>`;
  g.push(`<defs><linearGradient id="navfill" x1="0%" y1="0%" x2="0%" y2="100%"><stop stop-color="#468de5" stop-opacity=".22"/><stop offset="1" stop-color="#73abee" stop-opacity=".02"/></linearGradient></defs>`);
  for(const tick of bounds.ticks){
    const suffix=val==="total"?"%":"";
    const digits=bounds.step<.04?3:bounds.step<.5?2:bounds.step%1!==0?1:0;
    g.push(line(left,right,y(tick),y(tick)),textAt(left-8,y(tick)+4,fmt(tick,digits)+suffix));
  }
  g.push(line(left,right,y(base),y(base),"#a8b8c5",'stroke-dasharray="4 4"'));
  g.push(rect(left,start,right-left,bottom-start,"#f7f9fc"),line(left,right,start,start,"#d4e1ec"),
    line(left,right,bottom,bottom,"#d4e1ec"),textAt(left-8,start+7,event?"笔数":"回撤"),
    textAt(left-8,bottom,event?"0":pc(-below,false,below<10?2:1)));
  if(event)g.push(textAt(left-8,(start+bottom)/2+4,String(below)));
  if(event){
    series.forEach((s,j)=>{
      s.total.forEach((v,i)=>{
        if(!finite(v))return;
        const xx=x(i)-groupSize/2+j*barWidth, ww=Math.max(.6,barWidth-.55);
        const tone=compare?s.color:v>0?"#ca6053":v<0?"#228e7b":"#9aaabe";
        g.push(rect(xx,Math.min(y(0),y(v)),ww,Math.max(1,Math.abs(y(0)-y(v))),tone));
        g.push(rect(xx,yd(s.sizes[i]),ww,bottom-yd(s.sizes[i]),compare?s.color:"#83a6cf",'opacity=".76"'));
      });
    });
  }else{
    for(let j=series.length-1;j>=0;j--){
      const s=series[j], path=(v,f)=>v.map((a,i)=>`${!i?"M":s.mode==="settled"?"H":"L"}${x(i)}${i&&s.mode==="settled"?"V":" "}${f(a)}`).join("");
      const trace=path(s[val],y);
      if(!compare&&!s.type)g.push(`<path d="${trace}L${x(n-1)} ${mid}H${x(0)}Z" fill="url(#navfill)"/>`);
      g.push(`<path d="${trace}" fill="none" stroke="${s.color}" stroke-width="${s.type?1.35:compare?1.7:2}" stroke-linejoin="round" ${s.type?'stroke-dasharray="5 2"':""}/>`);
      if(s.dd){
        const dd=path(s.dd,yd);
        if(!compare)g.push(`<path d="${dd}L${x(n-1)} ${start}H${x(0)}Z" fill="#cce6e6"/>`);
        g.push(`<path d="${dd}" fill="none" stroke="${compare?s.color:"#258b88"}" stroke-width="1.3" stroke-linejoin="round"/>`);
      }
      g.push(`<circle cx="${x(n-1)}" cy="${y(s[val].at(-1))}" r="3.2" fill="${s.color}" stroke="white" stroke-width="1.3"/>`);
    }
  }
  const count=Math.max(2,Math.floor((right-left)/100));
  uniq(Array.from({length:count},(_,j)=>Math.round((n-1)*j/(count-1)))).forEach(i=>{
    const anchor=n===1?"middle":!i?"start":i===n-1?"end":"middle";
    const label=labelAt(i);
    g.push(textAt(x(i),h-6,n>6&&current.dates.length>245&&!event?label.slice(0,7):label,anchor));
  });
  box.innerHTML=`<svg class="series" width="100%" height="${h}" viewBox="0 0 ${w} ${h}" role="img" aria-label="${event?"事件收益与笔数":"累计收益与最大回撤"}，左右键切换日期，回车查看明细，拖选缩放" tabindex="0">${g.join("")}<g id="brush"></g><g id="cursor"></g></svg><div id="tip" hidden></div>`;
  const svg=$("svg",box),tip=$("#tip",box),cursor=$("#cursor",box);
  let pressed=null,hover=n-1;
  const point=e=>Math.min(n-1,Math.max(0,Math.round((e.clientX-svg.getBoundingClientRect().left-left)/dx-(event ? .5 : 0))));
  const show=i=>{
    hover=i;
    let marks=line(x(i),x(i),top,bottom,"#74869b",'stroke-dasharray="3 3"');
    const messages=series.map(s=>{
      const v=s[val][i];if(!finite(v))return "";
      if(!event)marks+=`<circle cx="${x(i)}" cy="${y(v)}" r="4" fill="${s.color}" stroke="#fff" stroke-width="2"/>`;
      return `<div>${dot(s.color)}${esc(s.name)}<b>${printValue(v)}</b>${s.dd?`<small>回撤 ${pc(s.dd[i],false)}</small>`:s.sizes?`<small>${s.sizes[i]} 笔</small>`:""}</div>`;
    });
    cursor.innerHTML=marks;
    tip.innerHTML=`<strong>${esc(labelAt(i))}</strong>${messages.join("")}`;
    tip.hidden=false;
    tip.style.left=Math.max(0,Math.min(w-tip.offsetWidth-1,x(i)>w*.55?x(i)-tip.offsetWidth-12:x(i)+12))+"px";
    if(pressed!==null)$("#brush").innerHTML=rect(Math.min(x(pressed),x(i)),top,Math.abs(x(i)-x(pressed)),bottom-top,"#2665c41e");
  };
  const hide=()=>{tip.hidden=true;cursor.innerHTML="";$("#brush").innerHTML="";};
  svg.onpointermove=e=>show(point(e));
  svg.onpointerleave=()=>{if(pressed===null)hide();};
  svg.onpointerdown=e=>{pressed=point(e);svg.setPointerCapture(e.pointerId);show(pressed);};
  svg.onpointercancel=()=>{pressed=null;hide();};
  svg.onpointerup=e=>{
    if(pressed===null)return;
    const i=point(e),a=labels[Math.min(i,pressed)],b=labels[Math.max(i,pressed)];
    pressed=null;$("#brush").innerHTML="";
    if(a!==b&&a.length===8&&b.length===8)setPeriod(a,b);
    else if(a===b){hide();dayReport(i);}
  };
  svg.onkeydown=e=>{
    if(["ArrowRight","ArrowLeft","Home","End"].includes(e.key)){
      e.preventDefault();show(e.key==="Home"?0:e.key==="End"?n-1:Math.max(0,Math.min(n-1,hover+(e.key==="ArrowRight"?1:-1))));
    }else if(e.key==="Enter"){e.preventDefault();hide();dayReport(hover);}
    else if(e.key==="Escape")hide();
  };
  svg.onblur=hide;
}
function exportCurve(){
  const plot=plotting(),event=current.event;
  const labels=plot.series.flatMap(s=>event?[s.name+" 日等权%",s.name+" 笔数"]:s.dd?[s.name+" 相对净值",s.name+" 累计%",s.name+" 回撤%"]:[s.name+" 相对净值",s.name+" 累计%"]);
  const inventory=!event&&!current.compare&&current.main.t.inventory;
  download((current.compare?"对比":current.main.p.title)+"_图表_"+current.from+"_"+current.to,["日期或区段",...labels,...(inventory?inventoryColumns:[])],
    plot.labels.map((d,i)=>[d,...plot.series.flatMap(s=>event?[s.total[i],s.sizes[i]]:s.dd?[s.values[i],s.total[i],s.dd[i]]:[s.values[i],s.total[i]]),...(inventory?inventory[position(current.main.t.dates,d)]:[])]));
}

// 点击账户曲线查看当日情况，按实际交易日期恢复收盘持仓，不显示未来的卖价或盈亏。
const inventoryColumns=["现金","持仓市值","持股只数","收盘买单","待卖笔数","当日买入","当日卖出","买入受阻","卖出受阻"];
function snapshot(m,d){
  if(!m.t.inventory)return null;
  const row=m.t.inventory[position(m.t.dates,d)];
  return Object.fromEntries(DB.inventoryFields.map((key,j)=>[key,row[j]]));
}
function dayReport(i){
  const {event,dates,summarized:ms}=current;
  if(event){
    const {labels,series}=plotting();
    const d=labels[i];
    if(!d)return;
    const title=d.length===8?date(d):d;
    const lines=ms.map((m,j)=>{
      const group=series[j],items=m.done.filter(r=>d.includes("Q")?r[2].slice(0,4)+"Q"+Math.ceil(+r[2].slice(4,6)/3)===d:r[2].startsWith(d));
      if(!items.length)return "";
      return `<h3>${esc(m.p.title)}</h3><p class="muted">日等权 ${delta(group.total[i],3)} · 已结 ${fmt(items.length)} 笔 · 胜率 ${pc(spanWin(items.map(r=>r[4])),false)}</p>
      <div class="scroll"><table><thead><tr><th>证券</th><th>买入日</th><th>卖出日</th><th>收益</th></tr></thead><tbody>
      ${items.map(r=>`<tr><td>${esc(r[0])} ${esc(r[1])}</td><td>${date(r[2])}</td><td>${date(r[3])}</td><td>${delta(r[4],3)}</td></tr>`).join("")}
      </tbody></table></div>`;
    }).join("");
    modal(title+" · 已结事件",`<p class="muted">按入场日归属，跟踪退出收益。日等权会先平均同日个股。</p>${lines}`,"day-report");return;
  }
  const d=dates[i];
  if(!d)return;
  const lines=ms.map((m,j)=>{
    const v=m.line.values,ret=100*(v[i]/(v[i-1]??1)-1);
    const t=snapshot(m,d);
    const names=(key,items)=>`<dt>${key}</dt><dd>${items.length?items.map(r=>esc([r[0],r[1]].filter(Boolean).join(" "))).join("、"):"—"}</dd>`;
    let activity="";
    if(!m.p.aggregate){
      const buys=m.rows.filter(r=>r[2]===d);
      const sells=m.rows.filter(r=>r[3]===d);
      const held=m.rows.filter(r=>r[2]<=d&&(!r[3]||r[3]>d));
      activity=`<dl class="trade-info">
        ${names("当日买入",buys)}${names("当日卖出",sells)}${names("收盘持有",held)}
        ${t?`<dt>原账户现金 / 持仓</dt><dd>${fmt(t.cash,4)} / ${fmt(t.marked,4)}</dd>
          <dt>收盘仓位</dt><dd>${pc(100*t.marked/(t.marked+t.cash),false)}</dd>
          <dt>收盘买单 / 待卖</dt><dd>${fmt(t.orders)} / ${fmt(t.sells_pending)}</dd>
          <dt>买入受阻 / 卖出受阻</dt><dd>${fmt(t.blocked_buys)} / ${fmt(t.blocked_sells)}</dd>`:""}
      </dl>`;
    }
    return `<section><h3>${dot(colors[j])} ${esc(m.p.title)}</h3>
      <div class="row day-result"><span>${m.mode==="settled"?"当日结算":"当日涨跌"} ${delta(ret)}</span><span>区间净值 ${fmt(v[i],4)}</span><span>回撤 ${pc(m.line.dd[i],false)}</span></div>
      ${activity||'<p class="muted">原档只提供净值，不含当日持仓。</p>'}</section>`;
  }).join("");
  modal(date(d)+" · 当日回放",`<div class="top">${btn("day-shift",icon("prev",15)+" 上一日",i-1,"",i===0?"disabled":"")}
   ${btn("period-day","查看当日 "+icon("day",14),d,"text")}
   ${btn("day-shift","下一日 "+icon("more",15),i+1,"",i+1===dates.length?"disabled":"")}</div>
   ${lines}${ms.some(m=>m.t.inventory)?'<p class="muted">现金和持仓市值以原账户初始权益 1 为单位。收盘买单是下一交易日的计划。</p>':""}`,"day-report");
}
