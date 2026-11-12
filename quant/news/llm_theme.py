# -*- coding: utf-8 -*-
"""纯 LLM 舆情→题材映射（替代关键词 DOMAIN_MAP）。

动机（2026-11-11）
------------------
`DOMAIN_MAP` 只覆盖 130 个题材，而 A 股同花顺题材有 1500+；
未覆盖的题材永远进不了池（实测「微软促美政府搁置中国光收发器禁令」
因 sentiment=neutral 被剔除，光模块 21 条新闻只剩 2 条）。

本模块把「题材归属 + 利好/利空 + 个股点名」全部交给 LLM，
不再依赖关键词与政策工具识别。

★ 2026-11-12 起：本模块是**选股主链路**（`theme_map.build_map(llm_only=True)`），
  不再是 `llm_judge.py` 那种「只作展示层」的兜底。线上每日 08:05 走这条路径。

约定
----
- 输入：一条新闻（title + content 截断） + 全量题材名白名单
- 输出：{"themes":[{"theme":str,"conf":0~1}], "sentiment":"positive|negative|neutral"}
- 无 key / 失败 ⇒ 返回 None（调用方降级到关键词，不抛异常）
- 结果按「新闻 hash + 题材名单 hash」落盘缓存，避免重复付费
"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT / "data" / "news" / "llm_cache"   # 按日分片：llm_cache/YYYYMMDD.jsonl

DEFAULT_BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com").rstrip("/")
_KEY_FILE = Path.home() / ".llm_api_key"
_MODEL_FILE = Path.home() / ".llm_model"


def _api_key() -> str:
    k = os.environ.get("LLM_API_KEY", "").strip()
    if k:
        return k
    if _KEY_FILE.exists():
        return _KEY_FILE.read_text(encoding="utf-8").strip()
    return ""


def _model() -> str:
    if _MODEL_FILE.exists():
        return _MODEL_FILE.read_text(encoding="utf-8").strip() or "deepseek-chat"
    return os.environ.get("LLM_MODEL", "deepseek-chat")


def _cache_key(text: str, whitelist_hash: str) -> str:
    return hashlib.sha1(f"{whitelist_hash}|{text[:600]}".encode()).hexdigest()


def load_cache(date: str, cutoff: str | None = None) -> dict[str, dict]:
    """只读「当日 + 前一日」两个分片（覆盖 18 小时跨天窗口）。

    更早的分片保留为快照（`llm_cache/YYYYMMDD.jsonl`），供未来回溯/重放，
    但**不参与每次运行的读取**——避免缓存无限增长拖慢启动。
    """
    import datetime as _dt
    try:
        d0 = _dt.datetime.strptime(date, "%Y%m%d")
    except Exception:  # noqa: BLE001
        d0 = _dt.datetime.now()
    out: dict[str, dict] = {}
    for d in (d0, d0 - _dt.timedelta(days=1)):
        f = CACHE_DIR / f"{d.strftime('%Y%m%d')}.jsonl"
        if not f.exists():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                if not r.get("k"):
                    continue
                # ★ 回测防前视：只接受「判定时刻 <= cutoff」的记录
                if cutoff and str(r.get("t") or "") > cutoff:
                    continue
                out[r["k"]] = r.get("v") or {}
            except Exception:  # noqa: BLE001
                continue
    return out


def append_cache(k: str, v: dict, date: str) -> None:
    """写入一条判断，带 `t`（判定时刻）。

    ★ `t` 是回测防前视的关键：回测 08:05 时点只能读 t<=08:05 的记录，
      否则会读到当天后来追加的判断（未来信息）。
    """
    import datetime as _dt
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    rec = {"k": k, "v": v, "t": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    with (CACHE_DIR / f"{date}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def judge_news(text: str, themes: list[str], *, timeout: int = 40) -> dict | None:
    """LLM 判断一条新闻的题材归属与利好/利空。失败返回 None。"""
    key = _api_key()
    text = (text or "").strip()
    if not key or not text:
        return None
    # 题材名太多会撑爆上下文：按 600 个一批由调用方传入；这里只做单批
    sys_prompt = (
        "你是 A 股投研分析师。给定一条新闻，判断：\n"
        "①它利好的 A 股概念题材（0~3 个，从名单里选，不得自创）；\n"
        "②它直接利好/利空的具体 A 股上市公司（0~5 家，**必须是真实存在的 A 股**，"
        "给出公司简称；新闻未点名但属于明确受益环节的龙头也可，但 conf 要低）；\n"
        "③整体对 A 股是利好还是利空。\n"
        '只输出 JSON：{"themes":[{"theme":"名单中的名字","conf":0.0~1.0}],'
        '"stocks":[{"name":"公司简称","conf":0.0~1.0,"role":"点名|受益|受损"}],'
        '"sentiment":"positive|negative|neutral"}\n'
        "判定要点：\n"
        "- 海外政策/大厂动作若影响中国产业链（搁置对华禁令、放宽出口），判 positive；\n"
        "- 公司扩产/中标/涨价判 positive；被处罚/减持/降价判 negative；\n"
        "- 与 A 股无关判 neutral，themes 与 stocks 为空；\n"
        "- **严禁编造公司名**；不确定就不给。\n"
        "- 题材名请用「同花顺概念/行业」的常见叫法（如 光模块/CPO/固态电池/低空经济），"
        "不要自造生僻名；本地会做名称→代码映射，对不上就丢弃。"
    )
    body = {
        "model": _model(),
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": text[:1800]},
        ],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        DEFAULT_BASE_URL + "/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        content = raw["choices"][0]["message"]["content"]
        obj = json.loads(content)
        th = [{"theme": str(x["theme"]), "conf": float(x.get("conf", 0.5))}
              for x in (obj.get("themes") or []) if str(x.get("theme") or "").strip()]
        st = [{"name": str(x["name"]).strip(),
               "conf": float(x.get("conf", 0.5)),
               "role": str(x.get("role") or "点名")}
              for x in (obj.get("stocks") or []) if str(x.get("name") or "").strip()]
        sent = str(obj.get("sentiment") or "neutral")
        if sent not in ("positive", "negative", "neutral"):
            sent = "neutral"
        return {"themes": th[:3], "stocks": st[:5], "sentiment": sent}
    except Exception:  # noqa: BLE001
        return None


def build_map_llm(date: str, themes: list[str], *, max_news: int = 99999,
                  workers: int = 16, cutoff: str | None = None) -> dict:
    """纯 LLM 构建某日「新闻 → 题材/个股」映射。

    参数
    ----
    date   : YYYYMMDD
    themes : 题材白名单（建议传全量 A 股题材名，1500 个左右）
    max_news: 最多处理多少条（控制成本）
    workers : 并发数
    cutoff  : 只接受「判定时刻 <= cutoff」的缓存记录（回测防前视）；
              None = 线上实跑，读全部可用缓存

    返回
    ----
    {"themes": {题材: {"count":n,"strong":n,"stocks":{name:conf},"samples":[...]}},
     "stocks": {股票名: {"conf":x,"sentiment":"positive","news":title}},
     "meta": {"date":..., "n_news":..., "n_hit":..., "cache_hits":...}}
    """
    import concurrent.futures as _cf
    from quant.news.theme_map import _load_news  # 复用同一套读取/去重

    rows = _load_news(date)
    if not rows:
        return {"themes": {}, "stocks": {}, "meta": {"date": date, "n_news": 0}}

    # ★ 2026-11-12：按发布时间**倒序**再截断。
    #   原实现取文件前 400 条（文件按抓取顺序），导致「脑机接口」这类
    #   排在第 2000+ 条的当日消息根本没被 LLM 看到。
    rows = [r for r in rows if (r.get("title") or "").strip()]
    rows.sort(key=lambda r: str(r.get("ts") or ""), reverse=True)
    rows = rows[:max_news]

    # ★ 2026-11-12：只保留最近 18 小时内的新闻（用户口径），防旧闻重炒。
    #   `ts` 形如 "2026-11-11 16:39:20"；无 ts 的保留（无法判断，不误杀）。
    import datetime as _dt
    _cut = _dt.datetime.now() - _dt.timedelta(hours=18)
    _kept = []
    for r in rows:
        _s = str(r.get("ts") or "")
        if not _s:
            _kept.append(r)
            continue
        try:
            if _dt.datetime.strptime(_s[:19], "%Y-%m-%d %H:%M:%S") >= _cut:
                _kept.append(r)
        except Exception:  # noqa: BLE001
            _kept.append(r)
    rows = _kept
    wl_hash = hashlib.sha1("|".join(sorted(themes)).encode()).hexdigest()[:10]
    cache = load_cache(date, cutoff)

    def _one(r):
        text = f"{r.get('title') or ''} {r.get('content') or ''}"
        k = _cache_key(text, wl_hash)
        if k in cache:
            return r, cache[k], True
        v = judge_news(text, themes)
        if v is not None:
            append_cache(k, v, date)
        return r, v, False

    hits, cache_hits, fails = 0, 0, 0
    agg_t: dict[str, dict] = {}
    agg_s: dict[str, dict] = {}
    with _cf.ThreadPoolExecutor(max_workers=workers) as ex:
        for r, v, cached in ex.map(_one, rows):
            if cached:
                cache_hits += 1
            if not v:
                fails += 1
                continue
            hits += 1
            title = (r.get("title") or "")[:80]
            sent = v.get("sentiment") or "neutral"
            for t in v.get("themes") or []:
                a = agg_t.setdefault(t["theme"], {"count": 0, "strong": 0,
                                                  "stocks": {}, "samples": []})
                a["count"] += 1
                if t.get("conf", 0) >= 0.8:
                    a["strong"] += 1
                if len(a["samples"]) < 3:
                    a["samples"].append(title)
            if sent == "positive":
                for s in v.get("stocks") or []:
                    cur = agg_s.get(s["name"])
                    if cur is None or s.get("conf", 0) > cur.get("conf", 0):
                        agg_s[s["name"]] = {"conf": s.get("conf", 0.5),
                                            "sentiment": sent, "news": title}

    return {"themes": agg_t, "stocks": agg_s,
            "meta": {"date": date, "n_news": len(rows), "n_hit": hits,
                     "cache_hits": cache_hits, "fail_count": fails,
                     "fail_pct": round(fails / max(1, len(rows)) * 100, 1),
                     "whitelist": len(themes)}}


_THS_CACHE: dict[str, dict] | None = None


def _ths_catalog(pro=None) -> dict[str, dict]:
    """本地同花顺题材目录：{name: {ts_code, count, type}}（A 股，含 N/I/S/TH）。"""
    global _THS_CACHE
    if _THS_CACHE is not None:
        return _THS_CACHE
    try:
        if pro is None:
            import sys
            sys.path.insert(0, str(ROOT))
            import scripts.backtest_plan_portfolio as BP
            pro = BP.TX._pro()
        df = pro.ths_index()
        df = df[df["exchange"] == "A"]
        _THS_CACHE = {
            str(r["name"]).strip(): {"ts_code": str(r["ts_code"]),
                                     "count": float(r["count"] or 0),
                                     "type": str(r["type"])}
            for _, r in df.iterrows()
        }
    except Exception:  # noqa: BLE001
        _THS_CACHE = {}
    return _THS_CACHE


# ★ 名称归一表（只解决「同义叫法」，不做语义判断；语义由 LLM 负责）
_NAME_ALIAS = {
    "光模块": "共封装光学(CPO)",
    "CPO": "共封装光学(CPO)",
    "光通信": "光纤概念",
    "光器件": "光纤概念",
}


def resolve_ths(name: str, pro=None) -> dict | None:
    """把 LLM 输出的题材名解析为同花顺指数。

    匹配优先级：精确 → 去括号后精确 → 双向包含（取成分股最多的那个）。
    解析不到返回 None（调用方丢弃，**绝不猜**）。
    """
    cat = _ths_catalog(pro)
    if not cat or not name:
        return None
    n = str(name).strip().replace("（", "(").replace("）", ")")
    n = _NAME_ALIAS.get(n, n)
    if n in cat:
        return {"name": n, **cat[n]}
    # 去括号
    import re as _re
    base = _re.sub(r"\(.*?\)", "", n).strip()
    if base and base in cat:
        return {"name": base, **cat[base]}
    # 双向包含：优先取 count 最大（覆盖面广）
    cand = []
    for k, v in cat.items():
        kb = _re.sub(r"\(.*?\)", "", k).strip()
        if n and (n in kb or kb in n):
            cand.append((v["count"], k, v))
    if cand:
        cand.sort(reverse=True)
        _, k, v = cand[0]
        return {"name": k, **v}
    return None
