#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 方案 C：LLM 兜底判断「政策消息利好哪个概念板块」（只作发现/展示层，未回测）。

定位（2026-10-23）
------------------
关键词 `DOMAIN_MAP` 匹配不到的政策消息（`build_map` 里 `labels=[]` 会被丢弃），
交给 LLM 做语义判断，补上关键词词典的盲区（突发新题材、词典外政策）。

★ 三条硬约束（不可越界）：
1. **只作发现/展示层**：结果不进选股闸门、不改变既有关键词映射、不参与回测。
   （LLM 有前视偏差 + 随机性，见 `theme_map.py` 顶部注释「为什么不能用 LLM 做主判据」。）
2. **可降级**：未配置 API key 时返回 `[]`，绝不打断主流程。
3. **可插拔**：走 OpenAI 兼容 `/v1/chat/completions`，DeepSeek/通义/智谱/OpenAI 通用，
   用标准库 `urllib`，不依赖任何第三方 SDK。

配置（环境变量，优先级从高到低）
--------------------------------
- `LLM_API_KEY`   必填；缺省读 `~/.llm_api_key` 文件；都没有 ⇒ 降级返回 `[]`
- `LLM_BASE_URL`  默认 `https://api.deepseek.com`
- `LLM_MODEL`     默认 `deepseek-chat`
"""
from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

DEFAULT_BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com").rstrip("/")
_KEY_FILE = Path.home() / ".llm_api_key"
_MODEL_FILE = Path.home() / ".llm_model"

# 题材候选名（供 LLM 参考，鼓励它优先复用**标准题材名**；允许提出候选池外的，由下游再校验）
_HINT_THEMES = (
    # ★ 标准题材名（= DOMAIN_MAP 已绑定的 26 个，尽量让 LLM 复用，避免「家电 vs 家用电器」式简称误判）
    "低空经济", "并购重组", "人工智能", "数据要素", "商业航天", "氢能源",
    "储能", "创新药", "信创", "国企改革", "固态电池", "机器人", "养老概念",
    "粮食概念", "军工", "跨境电商", "旅游概念", "辅助生殖", "半导体",
    "新能源汽车", "家用电器", "房地产", "水利", "证券", "银行", "东数西算",
    # 别名 / 相关（帮助 LLM 语义映射，不作为标准名）
    "飞行汽车", "大模型", "卫星互联网", "算力", "芯片", "银发经济", "种业",
    "冰雪经济", "出海", "光伏", "锂电池",
)


def api_key() -> str:
    """LLM API key：环境变量优先，其次 `~/.llm_api_key` 文件，都没有返回空串。"""
    k = os.environ.get("LLM_API_KEY", "").strip()
    if k:
        return k
    if _KEY_FILE.exists():
        return _KEY_FILE.read_text(encoding="utf-8").strip()
    return ""


def model_name() -> str:
    """模型名：环境变量 `LLM_MODEL` 优先，其次 `~/.llm_model` 文件，默认 `deepseek-chat`。"""
    m = os.environ.get("LLM_MODEL", "").strip()
    if m:
        return m
    if _MODEL_FILE.exists():
        return _MODEL_FILE.read_text(encoding="utf-8").strip()
    return "deepseek-chat"


def _post_chat(messages: list[dict], *, key: str, base_url: str,
               model: str, timeout: int = 30) -> str:
    """调 OpenAI 兼容 chat/completions，返回首个 choice 的文本。"""
    url = f"{base_url}/v1/chat/completions"
    payload = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": 0,          # ★ 确定性优先：判题材不需要创意
        "response_format": {"type": "json_object"},
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return (data.get("choices") or [{}])[0].get("message", {}).get("content", "")


def judge_theme(text: str, *, timeout: int = 30) -> list[dict]:
    """判断一条政策消息利好哪些概念板块。

    返回 `[{"theme": 题材名, "conf": 置信度0~1}, ...]`（按置信度降序，最多 5 个）。
    无 key / 调用失败 / 解析失败 ⇒ 返回 `[]`（降级，不抛异常）。
    """
    key = api_key()
    if not key:
        return []
    text = (text or "").strip()
    if not text:
        return []

    sys_prompt = (
        "你是 A 股政策题材研判助手。给定一条政策/产业消息，判断它利好哪些 A 股概念板块。"
        "只输出 JSON，格式 {\"themes\":[{\"theme\":\"题材名\",\"conf\":0.0~1.0}]}。"
        "题材名用 A 股常见概念名（例如：" + "、".join(_HINT_THEMES) + " 等），"
        "最多 5 个，按利好程度降序；若消息不涉及任何板块，返回空数组。"
        "不要输出任何 JSON 以外的文字。"
    )
    try:
        raw = _post_chat([
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": text[:2000]},
        ], key=key, base_url=DEFAULT_BASE_URL, model=model_name(), timeout=timeout)
        obj = json.loads(raw)
        out = []
        for t in (obj.get("themes") or []):
            nm = str(t.get("theme") or "").strip()
            if not nm:
                continue
            try:
                cf = float(t.get("conf") or 0.5)
            except (TypeError, ValueError):
                cf = 0.5
            out.append({"theme": nm, "conf": round(min(max(cf, 0.0), 1.0), 2)})
        out.sort(key=lambda x: -x["conf"])
        return out[:5]
    except Exception:  # noqa: BLE001
        # 网络/鉴权/解析任一失败都降级，不打断选股主流程
        return []
