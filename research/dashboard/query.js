"use strict";
// 大网格在单独线程解压、筛选、排序。只把当前页或导出的行发回界面。
let info=null, cols=[], ix=null, chain=Promise.resolve(), failed=false;
const types={u1:Uint8Array,u2:Uint16Array,i4:Int32Array};
function decode(s){
  if(Uint8Array.fromBase64)return Uint8Array.fromBase64(s);
  const txt=atob(s),buf=new Uint8Array(txt.length);
  for(let i=0;i<txt.length;i++)buf[i]=txt.charCodeAt(i);
  return buf;
}
async function add(index,encoded){
  if(failed)return;
  const c=info.columns[index];
  const stream=new Blob([decode(encoded)]).stream().pipeThrough(new DecompressionStream("gzip"));
  const raw=await new Response(stream).arrayBuffer();
  if(self.crypto?.subtle){
    const hash=new Uint8Array(await crypto.subtle.digest("SHA-256",raw));
    const actual=Array.from(hash,x=>x.toString(16).padStart(2,"0")).join("");
    if(actual!==c.check)throw Error("列校验失败，请检查数据包版本");
  }
  const arr=new types[c.dtype](raw);
  if(arr.length!==info.count||index!==cols.length)throw Error("数据包行数或列序不一致");
  cols.push(arr);
  postMessage({type:"progress",i:cols.length});
  if(cols.length===info.columns.length)postMessage({type:"ready"});
}
function query(m){
  const tests=[];
  for(const [key,v] of Object.entries(m.equals)){
    if(v!=="")tests.push({a:cols[+key],match:+v});
  }
  for(const [key,min,max] of m.ranges){
    if(key===""||(min===""&&max===""))continue;
    const c=info.columns[+key];
    tests.push({a:cols[+key],miss:c.missing,lo:min===""?-Infinity:+min*c.scale,hi:max===""?Infinity:+max*c.scale});
  }
  const words=m.q.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const needles=words.map(word=>info.columns.flatMap((c,k)=>c.values?
      [{a:cols[k],okay:c.values.map(v=>String(v).toLowerCase().includes(word))}]:[]));
  const all=new Uint32Array(info.count);let n=0;
  outer:for(let i=0;i<info.count;i++){
    for(let t=0;t<tests.length;t++){
      const s=tests[t],v=s.a[i];
      if(s.match!==undefined?v!==s.match:(v===s.miss||v<s.lo-1e-7||v>s.hi+1e-7))continue outer;
    }
    for(let w=0;w<needles.length;w++){
      const a=needles[w];let ok=false;
      for(let k=0;k<a.length;k++)if(a[k].okay[a[k].a[i]]){ok=true;break;}
      if(!ok)continue outer;
    }
    all[n++]=i;
  }
  ix=all.subarray(0,n);
  if(m.sort>=0){
    const a=cols[m.sort],c=info.columns[m.sort],sign=m.desc?-1:1;
    ix.sort((i,j)=>a[i]===c.missing?(a[j]===c.missing?0:1):a[j]===c.missing?-1:sign*(a[i]-a[j]));
  }
  page(m);
}
function row(i){
  const values=new Array(cols.length);
  for(let j=0;j<cols.length;j++){
    const c=info.columns[j],v=cols[j][i];
    values[j]=c.values?c.values[v]:v===c.missing?null:v/c.scale;
  }
  return values;
}
function page(m){
  const rows=Array.from(ix.subarray(m.start,m.start+m.size),row);
  postMessage({type:m.action==="download"?"download":"result",seq:m.seq,rows,total:ix.length,start:m.start});
}
self.onmessage=e=>{
  const m=e.data;
  chain=chain.then(async()=>{
    if(failed)return;
    if(m.action==="init")info=m.info;
    else if(m.action==="column")await add(m.index,m.encoded);
    else if(m.action==="query")query(m);
    else page(m);
  }).catch(err=>{failed=true;postMessage({type:"error",msg:String(err)});});
};
