"""批量转写来去由心视频。任一音频片段失败时不保存部分转写。"""

import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from research.theme_intraday.scripts.fetch_up_videos import PROJECT, bili_session


def api_key():
    key = os.environ.get("DEEPSEEK_API_KEY")
    if key:
        return key
    path = Path.home() / ".dsh/.quantbox-analysis.json"
    if path.exists():
        match = re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9_-]+)"', path.read_text(encoding="utf-8"))
        if match:
            return match.group(1)
    raise RuntimeError("未设置 DEEPSEEK_API_KEY")


def transcribe(video):
    import imageio_ffmpeg

    bv = video["bvid"]
    if not re.fullmatch(r"BV[0-9A-Za-z]+", bv):
        raise ValueError("视频编号无效")
    out = PROJECT / "transcripts" / f"{bv}.json"
    if out.exists() and json.loads(out.read_bytes()).get("transcript", "").strip():
        return "skip"
    key = api_key()
    with bili_session() as session, tempfile.TemporaryDirectory() as tmp:
        session.headers.update({"Referer": "https://www.bilibili.com/"})
        info = session.get(
            "https://api.bilibili.com/x/web-interface/view", params={"bvid": bv}, timeout=20
        ).json()["data"]
        audio = session.get(
            "https://api.bilibili.com/x/player/playurl",
            params={"bvid": bv, "cid": info["cid"], "fnval": 16, "qn": 64},
            timeout=20,
        ).json()["data"]["dash"]["audio"]
        url = max(audio, key=lambda x: x.get("bandwidth", 0))["baseUrl"]
        response = session.get(
            url, headers={"Referer": f"https://www.bilibili.com/video/{bv}/"}, timeout=90
        )
        response.raise_for_status()
        source, wav = Path(tmp) / "a.m4s", Path(tmp) / "a.wav"
        source.write_bytes(response.content)
        texts = []
        duration = int(info["duration"])
        for start in range(0, duration, 60):
            subprocess.run(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-y",
                    "-i",
                    str(source),
                    "-ss",
                    str(start),
                    "-t",
                    "60",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    str(wav),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            result = requests.post(
                "https://api.deepseek.com/v1/tools/asr",
                headers={"Authorization": "Bearer " + key},
                files={"file": ("a.wav", wav.read_bytes(), "audio/wav")},
                timeout=120,
            )
            result.raise_for_status()
            texts.append(result.json()["text"])
        text = "\n".join(texts).strip()
        if not text:
            raise ValueError("转写为空")
        record = dict(
            bvid=bv,
            title=info.get("title"),
            duration=duration,
            pubdate=info.get("pubdate"),
            transcript=text,
        )
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        return "ok"


def main():
    videos = json.loads((PROJECT / "videos.json").read_bytes())
    failed = False
    with ThreadPoolExecutor(max_workers=3) as executor:
        jobs = [(video["bvid"], executor.submit(transcribe, video)) for video in videos]
        for video, job in jobs:
            try:
                print(video, job.result(), flush=True)
            except Exception as exc:
                failed = True
                print(video, "ERR", type(exc).__name__, flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
