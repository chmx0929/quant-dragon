# -*- coding: utf-8 -*-
"""把08:00微博隔夜早报写入飞书「博主荐股追踪」页签。

列沿用该页签11列：
快照日/推荐日/博主/粉丝/代码/名称/推荐时间/来源/原帖摘要/跟踪状态/备注
- 可靠度(A/B/C)、原因、原帖URL写在原帖摘要/备注；
- 去重键=快照日+代码；
- 只写纸面观察，不下单。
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
def main():
 dry="--dry-run" in sys.argv
 p=R/"reports/weibo_overnight_summary.json"
 if not p.exists():print("NO_SUMMARY",p);return 2
 d=json.loads(p.read_text(encoding="utf-8"));picks=d.get("picks") or []
 try:seen=set(json.loads(STATE.read_text(encoding="utf-8")))
 except Exception:seen=set()
 now=datetime.datetime.now();day=now.strftime("%Y%m%d");rows=[]
 for x in picks[:25]:
  key=f"{day}|{x.get('code')}"
  if key in seen:continue
  mark="A" if x.get("score",0)>=3 else ("B" if x.get("score",0)>=2 else "C")
  link=" ".join(x.get("urls") or []) or "无链接"
  reason=x.get("reason") or ""
  sample=(x.get("sample") or "").replace("\n"," ")[:120]
  rows.append([day,day,",".join(x.get("bloggers") or []),"",x.get("code"),x.get("name"),now.strftime("%H:%M"),"隔夜早报",f"[{mark}] {reason}；{sample}"[:240],"纸面观察",f"链接：{link}"[:500]])
 if not rows and not picks:
  rows.append([day,day,"","","","","","无","无靠谱推荐","无","无数据或无可识别推荐"])
 if dry:
  print(json.dumps({"dry_run":True,"rows":rows[:5],"n":len(rows)},ensure_ascii=False,indent=1));return 0
 if not rows:print("NOTHING_NEW");return 0
 cfg=json.loads((R/"config/feishu_sheet.json").read_text(encoding="utf-8"));tok=tenant_token();token=cfg["spreadsheet_token"]
 base="https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/"+token
 meta=api("GET",base+"/sheets/query",tok);sheets=(meta.get("data") or {}).get("sheets") or []
 tab=next((s for s in sheets if s.get("title")==TAB),None)
 if not tab:
  api("POST","https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/"+token+"/sheets_batch_update",tok,{"requests":[{"addSheet":{"properties":{"title":TAB,"index":len(sheets)}}}]})
  meta=api("GET",base+"/sheets/query",tok);sheets=(meta.get("data") or {}).get("sheets") or [];tab=next(s for s in sheets if s.get("title")==TAB)
 sid=tab["sheet_id"];url="https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/"+token+"/values"
 api("PUT",url,tok,{"valueRange":{"range":f"{sid}!A1:K1","values":[HDR]}})
 cur=api("GET",url+f"/{sid}!A1:K10000",tok);vals=((cur.get("data") or {}).get("valueRange") or {}).get("values") or []
 last=0
 for i,r in enumerate(vals,1):
  if any(x is not None and str(x).strip() for x in r):last=i
 start=max(last+1,2);r=api("PUT",url,tok,{"valueRange":{"range":f"{sid}!A{start}:K{start+len(rows)-1}","values":rows}})
 if (r or {}).get("code")!=0:print("FEISHU_FAIL",r);return 3
 for x in rows:seen.add(f"{day}|{x[4]}")
 STATE.parent.mkdir(parents=True,exist_ok=True);STATE.write_text(json.dumps(sorted(seen),ensure_ascii=False),encoding="utf-8")
 print("FEISHU_OK",len(rows),"rows",TAB);return 0
if __name__=="__main__":sys.exit(main())
