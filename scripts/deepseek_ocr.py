# -*- coding: utf-8 -*-
"""DeepSeek OCR API 封装（图片 bytes -> 文本）。

密钥只从本机 ~/.dsh 配置读取，不写入仓库/日志；
接口：POST https://api.deepseek.com/v1/tools/ocr，purpose=text_recognition。
"""
import json,re,requests
from pathlib import Path
KEY=None
for p in [Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json"),Path(r"C:/Users/chmx0/.dsh/profiles/desktop/.dsh-market/discovery-compatibility-v1.json")]:
 try:
  t=p.read_text(encoding="utf-8",errors="ignore");m=re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9]+)"',t)
  if m:KEY=m.group(1);break
 except Exception:pass
def ocr_image(data,filename="img.jpg",content_type="image/jpeg",purpose="text_recognition",timeout=60):
 if not KEY:return ""
 try:
  r=requests.post("https://api.deepseek.com/v1/tools/ocr",headers={"Authorization":f"Bearer {KEY}"},files={"file":(filename,data,content_type)},data={"purpose":purpose},timeout=timeout)
  j=r.json();pages=j.get("pages") or []
  return "\n".join(str(p.get("text") or "") for p in pages).strip()
 except Exception:return ""
