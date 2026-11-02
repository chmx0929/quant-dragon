#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ LLM 舆情分类（2026-11-02 用户口径：**替代关键词做题材判定**）。

为什么改用 LLM
--------------
用户原话：「LLM 对舆情分析参与选股替代用关键词吧，相比于能不能回测，
我更在意分的对不对，分错了误导。」

实测支撑（2026-11-02 当日 4 条分歧，关键词错了 3 条）：
  · 燃气轮机企业融资      → 关键词归「保险」（错），LLM 给「燃气轮机/高端装备/军工/电力设备」
  · 中信证券半导体展望    → 关键词归「元宇宙」（错），LLM 给「半导体/芯片/人工智能」
  · 小米汽车 3 年 0 息    → 关键词归「保险」（错），LLM 给「小米汽车/新能源汽车/零部件」
分类错 ⇒ 候选池错 ⇒ 后面所有环节都白做。**准确性优先于可回测性**是用户的明确取舍。

与旧 `llm_judge.judge_theme` 的区别
-----------------------------------
| | 旧（方案 C） | 本模块 |
|:--|:--|:--|
| 角色 | 只提示、不进选股 | **直接进题材池** |
| 范围 | 只处理关键词判不出/分歧的 | **全量** |
| 调用 | 逐条 | **批量（一次 20 条）** |
| 缓存 | 无 | **按标题 hash 落盘**（同条永不重复付费） |
| 约束 | 无 | **只允许现有 130 领域名、每条 ≤3 个、带置信度** |

三条防发散约束（关键）
----------------------
1. **闭集**：只允许 `theme_map.DOMAIN_MAP` 里已有的题材名，LLM 自创的新词一律丢弃
   （否则一条舆情给 5 个题材，题材池从 10 个炸到 50 个，选股反而变模糊）。
2. **限量**：每条最多 3 个题材，按置信度取 top3。
3. **阈值**：置信度 <0.5 的不进池（只记录）。

降级
----
无 API key / 调用失败 / 超时 ⇒ 返回 `{}`，调用方自动回落到关键词映射。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "llm_cache"
_KEY_FILE = Path.home() / ".llm_api_key"
_MODEL_FILE = Path.home() / ".llm_model"

BATCH = 20                # 每次请求条数
MAX_THEMES_PER_NEWS = 3   # 每条舆情最多保留题材数（★ 与 engine/pick.MAX_THEMES_PER_PICK 不同义）
MIN_CONF = 0.50           # 进池最低置信度
STRONG_CONF = 0.70        # 强信号阈值


def api_key() -> str:
    k = os.environ.get("LLM_API_KEY", "").strip()
    if k:
        return k
    try:
        return _KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def base_url() -> str:
    return os.environ.get("LLM_BASE_URL", "https://api.deepseek.com").rstrip("/")


def model_name() -> str:
    m = os.environ.get("LLM_MODEL", "").strip()
    if m:
        return m
    try:
        m = _MODEL_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        m = ""
    return m or "deepseek-chat"


def _hkey(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:20]


def _cache_get(text: str) -> list[dict] | None:
    p = CACHE_DIR / ("%s.json" % _hkey(text))
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("themes")
    except (OSError, ValueError):
        return None


def _cache_put(text: str, themes: list[dict]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p = CACHE_DIR / ("%s.json" % _hkey(text))
    try:
        p.write_text(json.dumps({"text": text[:200], "themes": themes},
                                ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        print("[llm_classify] ⚠ 缓存写入失败（%s）—— 不影响本次结果" % type(e).__name__,
              file=__import__("sys").stderr)


def allowed_themes() -> set[str]:
    """闭集：只允许 DOMAIN_MAP 的**领域名**（value 的第 0 位）。

    DOMAIN_MAP 结构：`{"触发词": ("领域名", ("别名1", "别名2", ...))}`
    —— key 是触发词、`v[0]` 才是题材/领域名（130 个）。
    早期误把触发词当题材 ⇒ 词表取成空集，闭集约束失效、LLM 自创词全部放行。
    """
    try:
        from quant.news.theme_map import DOMAIN_MAP  # type: ignore
    except Exception:  # noqa: BLE001
        return set()
    out: set[str] = set()
    for _k, v in (DOMAIN_MAP or {}).items():
        if isinstance(v, (tuple, list)) and v:
            out.add(str(v[0]))          # 领域名
        elif isinstance(v, str):
            out.add(v)
    return out


def _post(messages: list[dict], *, key: str, timeout: int) -> str:
    body = json.dumps({
        "model": model_name(),
        "messages": messages,
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }).encode("utf-8")
    req = urllib.request.Request(
        base_url() + "/v1/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        obj = json.loads(r.read().decode("utf-8", "ignore"))
    return (obj.get("choices") or [{}])[0].get("message", {}).get("content", "") or ""


def _parse(raw: str, allowed: set[str]) -> dict[int, list[dict]]:
    """把 LLM 返回的 JSON 解析成 {批次内序号: [{theme, confidence}]}。"""
    try:
        obj = json.loads(raw)
    except ValueError:
        m = re.search(r"\{[\s\S]*\}", raw)
        if not m:
            return {}
        try:
            obj = json.loads(m.group(0))
        except ValueError:
            return {}
    items = obj.get("items") if isinstance(obj, dict) else obj
    if not isinstance(items, list):
        return {}
    out: dict[int, list[dict]] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            idx = int(it.get("i"))
        except (TypeError, ValueError):
            continue
        keep: list[dict] = []
        for t in (it.get("themes") or []):
            if isinstance(t, dict):
                name, conf = str(t.get("name") or ""), float(t.get("confidence") or 0)
            else:
                name, conf = str(t), 0.6
            if allowed and name not in allowed:
                continue          # 闭集：自创题材丢弃
            if conf < MIN_CONF:
                continue
            keep.append({"theme": name, "confidence": round(conf, 3)})
        keep.sort(key=lambda x: -x["confidence"])
        out[idx] = keep[:MAX_THEMES_PER_NEWS]
    return out


def classify(texts: list[str], *, timeout: int = 60,
             allowed: set[str] | None = None) -> dict[int, list[dict]]:
    """批量把舆情标题分类到题材。返回 {输入序号: [{theme, confidence}]}。

    缓存命中不发请求；无 key 直接返回 {}（调用方回落关键词）。
    """
    if not texts:
        return {}
    allowed = allowed if allowed is not None else allowed_themes()
    key = api_key()
    if not key:
        return {}

    # 缓存优先
    out: dict[int, list[dict]] = {}
    todo: list[tuple[int, str]] = []
    for i, t in enumerate(texts):
        c = _cache_get(t)
        if c is not None:
            out[i] = c
        else:
            todo.append((i, t))

    vocab = "、".join(sorted(allowed)) if allowed else "（无词表，自由给但需简短）"
    sys_msg = (
        "你是A股题材分类器。给定若干条新闻标题，判断每条**最可能带动哪个A股概念板块**。"
        "只能从给定词表中选，最多3个，按置信度降序。分不清就给空数组，不要硬凑。"
    )
    for s in range(0, len(todo), BATCH):
        chunk = todo[s:s + BATCH]
        lines = "\n".join("%d. %s" % (n, t.replace("\n", " ")[:120])
                          for n, (_i, t) in enumerate(chunk))
        user = (
            "可选题材词表（只能从这里选）：\n%s\n\n"
            "待分类标题（编号从0开始）：\n%s\n\n"
            '严格输出 JSON：{"items":[{"i":0,"themes":[{"name":"题材名","confidence":0.0}]}]}'
            % (vocab, lines)
        )
        try:
            raw = _post([{"role": "system", "content": sys_msg},
                         {"role": "user", "content": user}], key=key, timeout=timeout)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError):
            continue          # 本批失败 ⇒ 跳过（这些条走关键词）
        parsed = _parse(raw, allowed)
        for n, (orig_i, t) in enumerate(chunk):
            got = parsed.get(n) or []
            out[orig_i] = got
            _cache_put(t, got)      # 空结果也缓存，避免重复付费
    return out


def strong_pick(themes: list[dict]) -> list[str]:
    """从分类结果里取强信号题材名（≥0.70）。"""
    return [t["theme"] for t in (themes or []) if float(t.get("confidence") or 0) >= STRONG_CONF]


# ---------------------------------------------------------------- 题材 → 同花顺指数
_THS_CACHE: dict[str, str | None] = {}
_THS_NAMES: list[tuple[str, str]] = []


def _ths_names() -> list[tuple[str, str]]:
    """同花顺 A 股指数名（**概念 N + 行业 I**），返回 [(指数名, 清洗后的比较名)]。

    为什么两类都要：券商/银行/保险/半导体在「概念指数(N)」里**没有同名项**
    （只有"参股券商"、"第三代半导体"），它们属「行业指数(I)」。
    只查 N 会把这些核心题材全部映射失败（实测 2026-11-02）。
    清洗：去掉 `(A股)` 后缀与 `Ⅱ/Ⅲ/Ⅳ` 罗马数字（"证券Ⅲ" → "证券"）。
    """
    global _THS_NAMES
    if _THS_NAMES:
        return _THS_NAMES
    out: list[tuple[str, str]] = []
    try:
        from datahub.rate_limit import get_pro
        pro = get_pro()
        for tp in ("N", "I"):
            try:
                df = pro.ths_index(exchange="A", type=tp)
            except Exception as e:  # noqa: BLE001
                print("[llm_classify] ⚠ ths_index(type=%s) 失败（%s）" % (tp, type(e).__name__),
                      file=__import__("sys").stderr)
                continue
            for raw in df["name"].tolist():
                name = str(raw)
                clean = re.sub(r"[（(]A股[)）]", "", name)
                clean = re.sub(r"[ⅡⅢⅣⅠ]+$", "", clean).strip()
                out.append((name, clean))
    except Exception as e:  # noqa: BLE001
        print("[llm_classify] ⚠ 取同花顺指数表失败（%s）⇒ 新题材无法落地" % type(e).__name__,
              file=__import__("sys").stderr)
    _THS_NAMES = out
    return _THS_NAMES


def to_ths_theme(theme: str) -> str | None:
    """把 LLM 题材名映射到同花顺指数名。

    三级匹配（从严到宽）：
      1. **精确同名**
      2. **指数名包含该词**（"机器人" → "机器人概念"/"人形机器人"）
      3. **该词包含指数名**（"东数西算(算力)" ↔ "算力"）
    都失败 ⇒ 返回 None（该题材取不到成分股，**必须丢弃**，不能硬塞）。

    为什么必须做这一步：LLM 会给出「燃气轮机」「具身智能」这类**同花顺没有指数**的名字
    （实测 395 个概念指数里都不存在），直接用会导致"有题材、零成分股"，白占一个题材位。
    """
    if not theme:
        return None
    if theme in _THS_CACHE:
        return _THS_CACHE[theme]
    pairs = _ths_names()
    hit: str | None = None
    if pairs:
        # 1) 清洗后精确同名（优先；同名多条时取原名字符串最短的）
        exact = [raw for raw, clean in pairs if clean == theme]
        if exact:
            hit = min(exact, key=len)
        else:
            # 2) 清洗名包含该词 ⇒ 取最短（越短越接近母概念）
            sub = [(len(clean), raw) for raw, clean in pairs if theme in clean]
            if sub:
                hit = sorted(sub)[0][1]
            else:
                # 3) 该词包含清洗名（"东数西算(算力)" ↔ "算力"）
                # 规则3 要求指数名 ≥3 字：否则 "燃气轮机" 会误配到 "燃气Ⅲ"（实测 2026-11-02）
                sup = [(len(clean), raw) for raw, clean in pairs
                       if clean and len(clean) >= 3 and clean in theme]
                if sup:
                    hit = sorted(sup)[-1][1]
    _THS_CACHE[theme] = hit
    return hit


# ---------------------------------------------------------------- 直接产出「题材池」条目
def enrich_news(news_date: str, *, max_rows: int = 200,
                timeout: int = 180) -> tuple[dict[str, dict], dict]:
    """读 `data/news/news_<date>.jsonl` → LLM 分类 → 映射同花顺指数 → 题材池条目。

    返回 `(themes, diag)`：
      themes = {指数名: {"count": n, "strong": n, "samples": [...], "source": "llm"}}
      diag   = {"n_texts":.., "n_classified":.., "n_dropped":.., "dropped": {...}}

    三条落地规则（方案 B）：
      1. 置信度 ≥ `MIN_CONF`(0.50) 才进池；≥ `STRONG_CONF`(0.70) 计为 strong
      2. 题材名必须能映射到同花顺指数（`to_ths_theme`），**映射不上直接丢弃并记入 diag**
         —— 否则会出现「有题材、零成分股」，白占题材位（实测 燃气轮机/具身智能 无指数）
      3. 按题材去重计数，samples 保留前 3 条标题

    `max_rows`：只取前 N 条（默认 200）。全量 1700+ 条按 20/批要 85 次调用≈8 分钟，
    盘前时间窗不够；200 条≈10 次调用≈1 分钟，且已覆盖当日主要消息。
    """
    import json as _json
    date_iso = news_date
    if re.fullmatch(r"\d{8}", str(news_date)):
        date_iso = "%s-%s-%s" % (news_date[:4], news_date[4:6], news_date[6:])
    fp = ROOT / "data" / "news" / ("news_%s.jsonl" % date_iso)
    diag = {"news_file": fp.name, "n_texts": 0, "n_classified": 0,
            "n_dropped": 0, "dropped": {}}
    if not fp.exists():
        diag["error"] = "news file not found"
        return {}, diag

    texts: list[str] = []
    seen: set[str] = set()
    try:
        with fp.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = _json.loads(line)
                except ValueError:
                    continue
                t = str(r.get("title") or "").strip()
                if len(t) < 10 or t in seen:
                    continue
                seen.add(t)
                texts.append(t)
                if len(texts) >= max_rows:
                    break
    except OSError as e:  # noqa: BLE001
        diag["error"] = "read failed: %s" % type(e).__name__
        return {}, diag

    diag["n_texts"] = len(texts)
    res = classify(texts, timeout=timeout)
    themes: dict[str, dict] = {}
    dropped: dict[str, int] = {}
    for i, t in enumerate(texts):
        for item in (res.get(i) or []):
            name, conf = item["theme"], float(item["confidence"])
            ths = to_ths_theme(name)
            if not ths:
                dropped[name] = dropped.get(name, 0) + 1
                continue
            g = themes.setdefault(ths, {"count": 0, "strong": 0,
                                        "samples": [], "source": "llm"})
            g["count"] += 1
            if conf >= STRONG_CONF:
                g["strong"] += 1
            if len(g["samples"]) < 3:
                g["samples"].append(t[:80])
            diag["n_classified"] += 1
    diag["n_dropped"] = sum(dropped.values())
    diag["dropped"] = dict(sorted(dropped.items(), key=lambda x: -x[1])[:8])
    return themes, diag
