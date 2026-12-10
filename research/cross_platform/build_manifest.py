# -*- coding: utf-8 -*-
import json
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";C=A/"cross_platform_corpus"
weibo=len(list((C/"weibo").glob("*.json"))) if (C/"weibo").exists() else 0
zhihu=len(list((C/"zhihu").glob("*.json"))) if (C/"zhihu").exists() else 0
bili_meta=len(list((C/"bilibili_meta").glob("*.json"))) if (C/"bilibili_meta").exists() else 0
bili_search=len(list((C/"bilibili_search").glob("*.json"))) if (C/"bilibili_search").exists() else 0
bili_subs=set()
for d in ["up_batch_subs","bili_subtitles","bili_subtitles_95391373","bili_subtitles_3546929266952873"]:
 p=A/d
 if p.exists():
  for f in p.glob("*.json"): bili_subs.add(f.stem)
total=weibo+zhihu+bili_meta+bili_search+len(bili_subs)
man={"version":"CROSS-RADAR-v1","generated":"2026-12-10","target":3000,"total":total,
 "breakdown":{"weibo_posts":weibo,"zhihu_docs":zhihu,"bilibili_subtitles":len(bili_subs),"bilibili_meta":bili_meta,"bilibili_search":bili_search},
 "paths":{"weibo":"artifacts/cross_platform_corpus/weibo/","zhihu":"artifacts/cross_platform_corpus/zhihu/","bili_subs":["artifacts/up_batch_subs/","artifacts/bili_subtitles/","artifacts/bili_subtitles_95391373/","artifacts/bili_subtitles_3546929266952873/"],"bili_meta":"artifacts/cross_platform_corpus/bilibili_meta/","bili_search":"artifacts/cross_platform_corpus/bilibili_search/"},
 "note":"B站字幕、微博帖子、知乎正文/摘要、B站视频标题简介；贴吧正文被反爬拦截未计入。"}
(C/"manifest.json").write_text(json.dumps(man,ensure_ascii=False,indent=1),encoding="utf-8")
print(json.dumps(man,ensure_ascii=False,indent=1))
