import pickle,json
from pathlib import Path
from collections import defaultdict
R=Path(r"E:/quant-dragon");m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());md=sorted(m);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes());C=pickle.loads((R/"data/ths/concept_daily_585.pkl").read_bytes());TM=pickle.loads((R/"data/ths/ths_member.pkl").read_bytes())
def eligible(code):
 nm=str(names.get(code,""));c6=str(code)[:6]
 if nm.startswith(("ST","*ST","S*ST","SST","退市")):return False
 return c6.startswith(("600","601","603","605","000","001","002","003"))
# month -> trading days in market
months=defaultdict(list)
for d in md:months[d[:6]].append(d)
out=[]
for theme,x in C.items():
 if any(k in theme for k in ["昨日","成交前十","换手前十","样本股","指数","A股"]):continue
 dates=x["dates"];close=x["close"];mems=TM.get(str(x.get("code")),[])
 if len(mems)<8:continue
 pos={d:i for i,d in enumerate(dates)}
 for mo,days in months.items():
  ds=[d for d in days if d in pos]
  if len(ds)<10:continue
  a=close[pos[ds[0]]];b=close[pos[ds[-1]]]
  if not a or b/a-1<0.15:continue
  best=None
  for code in mems:
   if code not in names or not eligible(code):continue
   try:s=m[ds[0]][code]["close"];e=m[ds[-1]][code]["close"]
   except:continue
   if not s or not e:continue
   g=e/s-1
   first=None
   for d in ds:
    try:c=m[d][code]["close"]
    except:continue
    if c/s-1>=0.10:first=d;break
   if best is None or g>best["gain"]:best={"code":code,"gain":g,"first":first}
  if best:out.append({"month":mo,"theme":theme,"index_gain":b/a-1,"leader":str(names.get(best["code"],"")),"code":best["code"],"leader_gain":best["gain"],"first":best["first"],"members":len(mems)})
out.sort(key=lambda x:-x["index_gain"])
(R/"reports/leader_monthly.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print("events",len(out))
for mo in ["202410","202411","202503","202504","202509","202510","202603","202606","202609","202610","202611"]:
 for x in out:
  if x["month"]==mo and (x["theme"]=="华为昇腾" or x["index_gain"]>0.4):print(mo,round(x["index_gain"]*100,1),x["theme"],x["leader"],round(x["leader_gain"]*100,1),x["first"])
