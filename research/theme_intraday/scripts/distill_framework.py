"""显式运行时用模型从来去由心视频转写中提炼盘中主题交易框架。"""

import json
import sys
from pathlib import Path

import requests

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from research.theme_intraday.scripts.asr_batch import api_key
from research.theme_intraday.scripts.fetch_up_videos import PROJECT


def main():
    parts = []
    for path in sorted((PROJECT / "transcripts").glob("*.json")):
        d = json.loads(path.read_bytes())
        if d.get("transcript", "").strip():
            parts.append(f"### {d['bvid']} {d['title']}\n{d['transcript']}")
    if not parts:
        raise ValueError("无可用转写，未发起请求")
    prompt = """你是A股盘中主题交易研究员。下面是B站UP“来去由心”的视频转写。请提炼一个可独立研究的“盘中主题交易框架”，并与P01分开。
只输出JSON对象：
{"videos":[{"bvid":"","one_line":"","rules":[""]}],
 "framework":{"market_regime":[""],"theme_selection":[""],"premarket_scenarios":[""],"intraday_trigger":[""],"leader_and_capacity":[""],"entry":[""],"exit_risk":[""],"trend_etf":[""]},
 "stock_examples":[{"name":"","role":""}],
 "unverified_claims":[""],
 "research_hypotheses":[""]}
规则：只提取视频明确表达的内容；区分“盘前预案/盘中确认/低吸/趋势ETF”；区分龙头、前排、容量、辨识度、弹性；不要把它写成已验证策略；不确定的股票名标注“ASR不确定”。
""" + "\n\n".join(parts)

    body = {
        "model": "deepseek-chat",
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": prompt}],
    }
    response = requests.post(
        "https://api.deepseek.com/v1/chat/completions",
        headers={"Authorization": "Bearer " + api_key()},
        json=body,
        timeout=180,
    )
    response.raise_for_status()
    result = json.loads(response.json()["choices"][0]["message"]["content"])
    if not result.get("framework"):
        raise ValueError("模型未返回交易框架")
    (PROJECT / "analysis_llm.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
