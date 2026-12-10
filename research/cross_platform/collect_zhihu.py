# -*- coding: utf-8 -*-
import requests,json,time,re,html
from pathlib import Path
R=Path(r"E:/quant-dragon"); ART=R/"artifacts"; OUT=ART/"zhihu_corpus"; OUT.mkdir(exist_ok=True)
S=requests.Session(); S.headers.update({'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36','Referer':'https://www.zhihu.com/','Accept':'application/json, text/plain, */*'})
for c in json.loads((ART/"zhihu_cookies.json").read_text(encoding="utf-8")):
 S.cookies.set(c.get('name'),c.get('value'),domain=c.get('domain'),path=c.get('path','/'))
S.headers['x-xsrftoken']=S.cookies.get('_xsrf') or ''
queries=['龙头战法','情绪周期','集合竞价','一进二','首板 涨停','倍量','量价关系','涨停回踩','低吸战法','短线复盘','游资心法','交易系统',
'涨停 回马枪','弱转强','分歧 转一致','连板 梯队','竞价 弱转强','尾盘 买入','半路 打板','情绪 冰点','空间板','妖股 战法','退潮期','卡位 补涨','分时 承接','量比 选股']
items={}
for q in queries:
 for page in range(3):
  try:
   j=S.get('https://www.zhihu.com/api/v4/search_v3',params={'t':'general','q':q,'correction':1,'offset':page*20,'limit':20},timeout=20).json()
  except Exception: break
  for x in j.get('data') or []:
   o=x.get('object') or {}; t=o.get('type')
   if t=='answer':
    aid=o.get('id'); qq=o.get('question') if isinstance(o.get('question'),dict) else {}
    title=qq.get('title') or ''
    items.setdefault(f'answer_{aid}',{'type':'answer','id':aid,'question':title,'excerpt':o.get('excerpt',''),'votes':o.get('voteup_count') or 0})
   elif t=='article':
    aid=o.get('id'); items.setdefault(f'article_{aid}',{'type':'article','id':aid,'question':o.get('title') or '','excerpt':o.get('excerpt',''),'votes':o.get('voteup_count') or 0})
  time.sleep(0.6)
print('candidates',len(items),flush=True)
# 只取前 120 个（按 votes 排序）
cand=sorted(items.values(),key=lambda x:-(x.get('votes') or 0))[:180]
ok=0; fail=0
for k,it in enumerate(cand,1):
 try:
  if it['type']=='answer':
   u=f"https://www.zhihu.com/api/v4/answers/{it['id']}"; params={'include':'content,voteup_count,comment_count,created_time,author,question'}
  else:
   u=f"https://www.zhihu.com/api/v4/articles/{it['id']}"; params={'include':'content,voteup_count,comment_count,created_time,author'}
  r=S.get(u,params=params,timeout=20); j=r.json()
  if r.status_code!=200 or j.get('error'): fail+=1; time.sleep(0.7); continue
  content=re.sub(r'<[^>]+>','\n',j.get('content') or ''); content=html.unescape(content); content=re.sub(r'\n{3,}','\n\n',content).strip()
  if len(content)<300: fail+=1; continue
  meta={'type':it['type'],'id':it['id'],'question':it.get('question') or (j.get('question') or {}).get('title') if isinstance(j.get('question'),dict) else it.get('question'),'title':j.get('title') or it.get('question'),'author':(j.get('author') or {}).get('name'),'created':j.get('created_time'),'votes':j.get('voteup_count'),'url':j.get('url') or j.get('url_token')}
  (OUT/f"{it['type']}_{it['id']}.json").write_text(json.dumps({'meta':meta,'content':content},ensure_ascii=False,indent=1),encoding='utf-8')
  (OUT/f"{it['type']}_{it['id']}.txt").write_text((meta.get('question') or '')+'\n'+(meta.get('title') or '')+'\n\n'+content,encoding='utf-8')
  ok+=1
  if k%20==0: print(k,'ok',ok,'fail',fail,flush=True)
 except Exception as e: fail+=1; time.sleep(0.5)
 time.sleep(0.35)
print('DONE',ok,fail)
json.dump({'queries':queries,'candidates':len(items),'saved':ok,'fail':fail},open(ART/'zhihu_corpus_status.json','w',encoding='utf-8'),ensure_ascii=False,indent=1)
