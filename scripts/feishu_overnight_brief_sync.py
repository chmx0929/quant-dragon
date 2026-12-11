# -*- coding: utf-8 -*-
"""把08:00微博隔夜早报写入飞书「博主荐股追踪」。

用法：
  python scripts/feishu_overnight_brief_sync.py --replace   # 清理当日旧早报并重写（08:00用）
  ... --dry-run
列沿用11列；原帖摘要列含可靠度/原因，备注列含可溯源URL。
"""
import json,sys,urllib.request,datetime
from pathlib import Path
R=Path(r"E:/quant-dragon");sys.path.insert(0,str(R))
from scripts.feishu_track_sheet import tenant_token
TAB="博主荐股追踪"
HDR=["快照日","推荐日","博主","粉丝","代码","名称","推荐时间","来源","原帖摘要","跟踪状态","备注"]
STATE=R/"artifacts/weibo_kol/overnight_brief_sent.json"
def api(method,url,tok,body=None):
 data=json.dumps(body).encode() if body is not None else None
 req=urllib.request.Request(url,data=data,method=method);req.add_header("Authorization","Bearer "+tok);req.add_header("Content-Type","application/json")
 with urllib.request.urlopen(req,timeout=30) as r:return json.loads(r.read().decode())
def build():
 p=R/"reports/weibo_overnight_summary_llm.json"
 if not p.exists():p=R/"reports/weibo_overnight_summary.json"
 if not p.exists():return [],[]
 d=json.loads(p.read_text(encoding="utf-8"));picks=d.get("picks") or []
 now=datetime.datetime.now();day=now.strftime("%Y%m%d");rows=[]
 for x in picks[:25]:
  mark="A" if x.get("score",0)>=3 else ("B" if x.get("score",0)>=2 else "C")
  ev=[e for e in (x.get("evidence") or []) if e.get("url")]
  if ev:
   link="；".join(f"{e.get('blogger','未知')}：{e['url']}" for e in ev)
  else:
   link="；".join(x.get("urls") or []) or "无链接"
  reason=x.get("reason") or "";sample=(x.get("sample") or "").replace("\n"," ")[:120]
  rows.append([day,day,",".join(x.get("bloggers") or []),"",x.get("code"),x.get("name"),now.strftime("%H:%M"),"隔夜早报",f"[{mark}] {reason}；{sample}"[:240],"纸面观察",f"博主原帖：{link}"[:2000]])
 if not rows:rows.append([day,day,"","","","","","无","无靠谱推荐","无","无数据或无可识别推荐"])
 return d,rows
def main():
 dry="--dry-run" in sys.argv;replace="--replace" in sys.argv
 d,rows=build();day=rows[0][0]
 if dry:print(json.dumps({"dry_run":True,"replace":replace,"rows":rows[:3],"n":len(rows)},ensure_ascii=False,indent=1));return 0
 cfg=json.loads((R/"config/feishu_sheet.json").read_text(encoding="utf-8"));tok=tenant_token();token=cfg["spreadsheet_token"]
 base="https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/"+token
 meta=api("GET",base+"/sheets/query",tok);sheets=(meta.get("data") or {}).get("sheets") or []
 tab=next((s for s in sheets if s.get("title")==TAB),None)
 if not tab:
  api("POST","https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/"+token+"/sheets_batch_update",tok,{"requests":[{"addSheet":{"properties":{"title":TAB,"index":len(sheets)}}}]})
  meta=api("GET",base+"/sheets/query",tok);sheets=(meta.get("data") or {}).get("sheets") or [];tab=next(s for s in sheets if s.get("title")==TAB)
 sid=tab["sheet_id"];url="https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/"+token+"/values"
 cur=api("GET",url+f"/{sid}!A1:K10000",tok);vals=((cur.get("data") or {}).get("valueRange") or {}).get("values") or []
 last_old=1
 for i,r in enumerate(vals,1):
  if any(x is not None and str(x).strip() for x in r):last_old=i
 if replace:
  keep=[]
  for r in vals:
   if len(r)>=8 and str(r[0] or "").strip()==day and str(r[7] or "").strip()=="隔夜早报":continue
   if not r or not any(x is not None and str(x).strip() for x in r):continue
   keep.append(r)
  if not keep or str(keep[0][0] or "").strip()!="快照日":keep=[HDR]+keep
  exist={ (str(r[0]).strip(),str(r[4]).strip()) for r in keep if len(r)>=5 and r[0] is not None and r[4] is not None }
  rows=[r for r in rows if (str(r[0]).strip(),str(r[4]).strip()) not in exist]
  allrows=keep+rows
  if len(allrows)<last_old:allrows=allrows+[[""]*11]*(last_old-len(allrows))
 else:
  last=1
  for i,r in enumerate(vals,1):
   if any(x is not None and str(x).strip() for x in r):last=i
  allrows=[HDR]+vals[1:last]+rows
 r=api("PUT",url,tok,{"valueRange":{"range":f"{sid}!A1:K{len(allrows)}","values":allrows}})
 if (r or {}).get("code")!=0:print("FEISHU_FAIL",r);return 3
 try:seen=set(json.loads(STATE.read_text(encoding="utf-8")))
 except Exception:seen=set()
 for x in rows:seen.add(f"{day}|{x[4]}")
 STATE.parent.mkdir(parents=True,exist_ok=True);STATE.write_text(json.dumps(sorted(seen),ensure_ascii=False),encoding="utf-8")
 print("FEISHU_OK",len(rows),"rows",TAB,"replace",replace);return 0
if __name__=="__main__":sys.exit(main())
