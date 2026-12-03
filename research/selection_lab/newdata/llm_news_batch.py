#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DeepSeek-V4.1-Flash batch scorer for historical daily policy headlines."""
from __future__ import annotations
import json, os, re, sys, time
from pathlib import Path
import urllib.request
ROOT=Path(r"E:/quant-dragon"); SRC=ROOT/"research/selection_lab/newdata/major_news"; OUT=ROOT/"research/selection_lab/newdata/llm_daily_scores.json"
KEY=os.environ.get("DEEPSEEK_API_KEY","")
if not KEY: raise SystemExit("missing key")
def headlines(day):
 p=SRC/f"news_{day[:4]}-{day[4:6]}-{day[6:]}.jsonl"
 if not p.exists(): return []
 out=[]
 for line in p.read_text(encoding="utf-8",errors="ignore").splitlines():
  try: r=json.loads(line)
  except Exception: continue
  t=str(r.get("title") or "").strip()
  if not t: continue
  if any(k in t for k in ("政策","国务院","央行","财政部","证监会","降准","降息","贴息","补贴","专项债","基金","监管","会议","规划","支持","扩大","改革","关税","美联储","就业","CPI","PMI")):
   out.append(t)
 return out[:12]
def call(days):
 blobs=[]
 for d in days:
  hs=headlines(d)
  blobs.append(d+" | "+" ; ".join(hs) if hs else d+" | 无显著政策标题")
 prompt="你是A股短线市场状态判断器。根据每个日期收盘前已公开的标题，只判断该日之后下一个交易日A股整体风险偏好。分数范围-2到2：2=强风险偏好/政策强利好，1=偏多，0=中性，-1=偏空，-2=强避险。只依据标题字面，不要使用未来信息，不要解释。\n返回严格JSON对象，key为日期，value为整数分数。\n\n"+"\n".join(blobs)
 data=json.dumps({"model":"deepseek-flash","messages":[{"role":"user","content":prompt}],"temperature":0.1,"max_tokens":4000,"reasoning_effort":"low"}).encode()
 req=urllib.request.Request("https://api.deepseek.com/chat/completions",data=data,headers={"Authorization":"Bearer "+KEY,"Content-Type":"application/json"})
 with urllib.request.urlopen(req,timeout=180) as r:
  j=json.loads(r.read().decode()); txt=j["choices"][0]["message"].get("content") or ""
 m=re.search(r"\{.*\}",txt,re.S)
 if not m: return {}
 try:
  obj=json.loads(m.group(0)); return {str(k):int(v) for k,v in obj.items() if re.fullmatch(r"\d{8}",str(k))}
 except Exception: return {}
def main():
 days=sorted(p.stem.replace("news_","").replace("-","") for p in SRC.glob("news_*.jsonl"))
 out={}
 if OUT.exists():
  try: out=json.loads(OUT.read_text(encoding="utf-8"))
  except Exception: out={}
 todo=[d for d in days if d not in out]
 print("days",len(days),"todo",len(todo),flush=True)
 for i in range(0,len(todo),5):
  batch=todo[i:i+5]
  try:
   got=call(batch); out.update(got)
   print("[llm]",i+len(batch),"/",len(todo),"got",len(got),flush=True)
  except Exception as e:
   print("[err]",batch[0],type(e).__name__,str(e)[:120],flush=True); time.sleep(2)
  OUT.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
 print("saved",len(out),OUT,flush=True)
if __name__=="__main__": main()
