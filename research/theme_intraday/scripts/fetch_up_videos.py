"""抓取来去由心视频，按作者精确过滤。搜索结果与已有样本合并。"""

import json
import re
import time
from pathlib import Path

import requests

PROJECT = Path(__file__).resolve().parents[1]
ARTIFACTS = PROJECT.parents[1] / "artifacts"


def bili_session():
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0", "Referer": "https://search.bilibili.com/"})
    for c in json.loads((ARTIFACTS / "bili_logged_cookies.json").read_bytes()):
        session.cookies.set(
            c["name"], c["value"], domain=c.get("domain", "").lstrip("."), path=c.get("path", "/")
        )
    return session


def main():
    out = PROJECT / "videos.json"
    videos = {v["bvid"]: v for v in json.loads(out.read_bytes())} if out.exists() else {}
    queries = [
        "来去由心",
        "来去由心 盘前预案",
        "来去由心 主题",
        "来去由心 复盘",
        "来去由心 低吸",
        "来去由心 龙头",
    ]
    with bili_session() as session:
        for q in queries:
            for page in range(1, 4):
                response = session.get(
                    "https://api.bilibili.com/x/web-interface/search/type",
                    params={"search_type": "video", "keyword": q, "page": page},
                    timeout=20,
                )
                response.raise_for_status()
                data = response.json()
                if data.get("code") != 0:
                    raise RuntimeError(f"搜索失败 {data.get('code')}，原样本保留")
                for v in (data.get("data") or {}).get("result") or []:
                    bv = v.get("bvid")
                    if v.get("author") != "来去由心" or not bv:
                        continue
                    videos[bv] = dict(
                        bvid=bv,
                        title=re.sub(r"<[^>]+>", "", v.get("title") or ""),
                        pubdate=v.get("pubdate"),
                        duration=v.get("duration"),
                        play=v.get("play"),
                        desc=re.sub(r"<[^>]+>", "", v.get("description") or "")[:300],
                    )
                time.sleep(0.8)
    rows = sorted(videos.values(), key=lambda x: x.get("pubdate") or 0, reverse=True)
    if rows:
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print("videos", len(rows))


if __name__ == "__main__":
    main()
