# -*- coding: utf-8 -*-
"""历史政策消息回补 —— 把 tushare `major_news` 拉成本项目 `news_<date>.jsonl` 格式。

为什么需要它
------------
`quant/news/theme_map.py`（消息驱动选股的入口）依赖 `data/news/news_<date>.jsonl`。
而线上抓取的 `pro.news()`（滚动快讯，购房贴息那批的来源）**只保留约 13 小时窗口**，
`start_date/end_date` 参数被服务端忽略（2026-10-01 实测：传 09-29 与 09-30 都返回
同一批 1500 条，时间范围恒为「昨天 12:33 ~ 今天 01:13」）。

⇒ 想让「消息驱动选股」做**样本外回测**，必须找到可回溯的接口。

可用通道（2026-10-01 实测）
--------------------------
  pro.major_news(start_date, end_date, offset, limit)
    · 可回溯到 **2024-08** 之前；
    · 每天 400 ~ 2400 条（分页 offset 有效，800/页）；
    · 分页**按 pub_time 倒序、时间边界无缝衔接**——
      实测 20260302：p0 覆盖 18:31~23:59，p1 覆盖 15:06~18:30，p2 覆盖 09:32~15:06，
      页间重叠仅 1~2 条 ⇒ 全量可拼。
    · 质量：能捞出真政策消息（20260930 捞出「购房贴息」10 条，
      与当日 flash 口径**同源同义**），但**不只有**政策 —— 也含大量个股报道，
      由下游 `_is_policy_positive` 三道门槛过滤。

不做什么
--------
  · 不碰 `data/news/` 里的实盘文件 —— 回补数据一律写 `data/news/backfill/`，
    与实盘隔离（纪律 10：派生物隔离开，避免污染线上口径）。
  · 不做情感/题材判定 —— 那是 `theme_map` 的职责，本脚本只负责**忠实落库**。

用法
----
    E:/anaconda3/python.exe scripts/backfill_news.py --start 2025-10-01 --end 2026-09-30
    E:/anaconda3/python.exe scripts/backfill_news.py --dates 20260930,20260929
    E:/anaconda3/python.exe scripts/backfill_news.py --start 2026-01-01 --end 2026-09-30 --resume

参数
----
  --start / --end : 日期区间（含端点），自动按 trade_cal 过滤出**交易日**；
  --dates         : 显式日期列表（YYYYMMDD，逗号分隔），与 --start/--end 互斥；
  --resume        : 跳过已存在的文件（断点续跑）；
  --out           : 输出目录，默认 data/news/backfill/；
  --sleep         : 每次请求间隔秒数（默认 0.25，防限流）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402
from datahub.adapters.base import BaseAdapter  # noqa: E402

#: **降级计数器**（P2-H，2026-10-06）：口径降级必须留痕、可被事后归因。
#  ★ 原先三处 `except Exception: pass` 会把「口径悄悄变了」这件事完全吞掉：
#    ST 名单缺失 ⇒ 样本混入 ST；指数取数失败 ⇒ 滑到合成代理指数；
#    政策标签解析失败 ⇒ category 静默降级。这些都属纪律 12 那一类。
_FALLBACKS: dict[str, int] = {}

# 分页上限：实测单日最多约 2400 条，给 6 页余量
_MAX_PAGES = 6
_PAGE = 800


def _log(msg: str) -> None:
    print(msg, flush=True)


def _fmt(date: str) -> str:
    """YYYYMMDD -> YYYY-MM-DD"""
    return f"{date[:4]}-{date[4:6]}-{date[6:]}"


def trade_dates(start: str, end: str) -> list[str]:
    """区间内的交易日（YYYYMMDD 升序）。★ 用 trade_cal 确认，勿用本地推算。"""
    from datahub.rate_limit import get_pro
    pro = get_pro()
    df = pro.trade_cal(exchange="SSE",
                       start_date=start.replace("-", ""),
                       end_date=end.replace("-", ""))
    if not len(df):
        return []
    opens = df[df["is_open"] == 1]["cal_date"].astype(str).tolist()
    return sorted(opens)


def fetch_day(date: str, sleep: float = 0.25) -> list[dict]:
    """拉某日全部 major_news，返回原始 dict 列表（已按 url+title 去重）。"""
    from datahub.rate_limit import get_pro
    pro = get_pro()
    ds = _fmt(date)
    frames: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for page in range(_MAX_PAGES):
        off = page * _PAGE
        try:
            df = pro.major_news(start_date=f"{ds} 00:00:00",
                                end_date=f"{ds} 23:59:59",
                                offset=off, limit=_PAGE)
        except Exception as e:  # noqa: BLE001
            _log(f"    [warn] {date} offset={off} 请求失败: {str(e)[:120]}")
            break
        if not len(df):
            break
        for _, r in df.iterrows():
            title = str(r.get("title") or "").strip()
            url = str(r.get("url") or "")
            if not title:
                continue
            k = (url, title)
            if k in seen:
                continue
            seen.add(k)
            frames.append({
                "title": title,
                "url": url,
                "pub_time": str(r.get("pub_time") or ""),
                "src": str(r.get("src") or ""),
            })
        if len(df) < _PAGE:
            break
        time.sleep(sleep)
    return frames


def to_news_rows(raw: list[dict], date: str) -> list[dict]:
    """转成 data/news/news_<date>.jsonl 的同构记录。

    ★ 字段必须与 `scripts/merge_news.py` 产出的实盘文件**逐字段对齐**，
      否则下游 `_load_news` 读进来会缺键、静默改变口径（纪律 10）。
    关键差异：
      · source  = "tushare.major_news"（标明可回补通道，便于事后区分口径）
      · category= **按内容判定**（policy / flash）——
                  ★ 2026-10-01 修正：初版把 major_news 一律标 `policy`，后果是
                    `_is_policy_positive` 的「工具 ∧ category=='policy'」恒真 ⇒
                    门槛形同虚设：「降息50个基点！直线大跳水」这类**行情播报**
                    也进了题材池（实测 货币宽松 一年触发 221 天 == 92% 交易日）。
                    现在只在**标题含政策主体/语境**时才标 policy，否则标 flash，
                    让门槛的第三通道（权威机构/语境词）真正起作用。
      · tags    : 命中的政策工具
      · ts      = pub_time（原文发布时间，用于跨源去重时取最早）
    """
    CS = BaseAdapter.classify_sentiment
    # 政策主体/语境（≥1 即视为 policy 分类，否则 flash）——
    # 与 quant.news.sentiment 同一份词表，避免两处口径漂移（纪律 11 同源原则）。
    try:
        from quant.news.sentiment import POLICY_CONTEXT, POLICY_HINT
        _POL_WORDS = tuple(POLICY_HINT) + tuple(POLICY_CONTEXT)
    except Exception:  # noqa: BLE001
        _POL_WORDS = ()
    ingested = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows: list[dict] = []
    for r in raw:
        title = r["title"]
        url = r["url"] or None
        ts = r["pub_time"] or ""
        # raw_id：跨进程稳定（不用 hash()，纪律 7）
        import hashlib
        rid = "major_" + hashlib.sha1(f"{url}|{title}".encode("utf-8")).hexdigest()[:20]
        tags: list[str] = []
        try:
            from quant.news.sentiment import label_policy_tools
            tags = [f"工具:{t}" for t in label_policy_tools(title)]
        except Exception as e:  # noqa: BLE001
            # ★ P2-H（2026-10-06）：原先静默 `pass` ⇒ 政策工具标签解析失败时
            #   `tags` 为空 ⇒ 该行 `cat` **静默从 policy 降级为 flash**。
            #   这是「口径静默变更」（纪律 12 那一类），必须留痕 + 计数。
            _FALLBACKS["policy_label_fail"] = _FALLBACKS.get("policy_label_fail", 0) + 1
            print(f"[backfill] ⚠ 政策工具标签解析失败（{type(e).__name__}: {e}）"
                  f"—— 该条 category 降级为 flash", file=sys.stderr)
        cat = "policy" if (tags and any(w in title for w in _POL_WORDS)) else "flash"
        rows.append({
            "source": "tushare.major_news",
            "ts": ts,
            "category": cat,
            "title": title,
            "content": title,          # major_news 只给标题，正文即标题
            "tags": tags,
            "url": url,
            "dedup_key": rid,
            "ingested_at": ingested,
            "sentiment": CS(title),
            "sentiment_score": 0.0,
        })
    return rows


def write_day(rows: list[dict], date: str, out_dir: Path) -> Path:
    """写 news_<date>.jsonl（与实盘同构）。返回路径。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    fp = out_dir / f"news_{_fmt(date)}.jsonl"
    with fp.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return fp


def reclassify_dir(out_dir: Path) -> int:
    """就地重标 `category`（不改其他字段、不联网）。

    用途：口径调整后（如 2026-10-01 把 major_news 从"一律 policy"改为按内容判定），
    无需重新联网拉取 —— 本地 225MB 数据重标只需秒级。
    """
    try:
        from quant.news.sentiment import POLICY_CONTEXT, POLICY_HINT, label_policy_tools
        _POL_WORDS = tuple(POLICY_HINT) + tuple(POLICY_CONTEXT)
    except Exception:  # noqa: BLE001
        _POL_WORDS = ()
        label_policy_tools = None  # type: ignore

    files = sorted(out_dir.glob("news_*.jsonl"))
    changed = total = 0
    for fp in files:
        rows = []
        with fp.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                total += 1
                title = r.get("title") or ""
                tools = label_policy_tools(title) if label_policy_tools else []
                new_cat = "policy" if (tools and any(w in title for w in _POL_WORDS)) else "flash"
                if r.get("category") != new_cat:
                    r["category"] = new_cat
                    changed += 1
                rows.append(r)
        with fp.open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    _log(f"重标完成：{len(files)} 个文件 / {total} 条，category 变更 {changed} 条")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="历史政策消息回补（major_news → news_<date>.jsonl）")
    ap.add_argument("--start", default=None, help="起始日 YYYY-MM-DD")
    ap.add_argument("--end", default=None, help="结束日 YYYY-MM-DD")
    ap.add_argument("--dates", default=None, help="显式日期列表 YYYYMMDD,逗号分隔")
    ap.add_argument("--out", default=None, help="输出目录，默认 data/news/backfill/")
    ap.add_argument("--sleep", type=float, default=0.25, help="请求间隔秒（默认 0.25）")
    ap.add_argument("--resume", action="store_true", help="跳过已存在的文件")
    ap.add_argument("--dry-run", action="store_true", help="只列出将要处理的交易日")
    ap.add_argument("--reclassify", action="store_true",
                    help="就地重标 category（不联网；口径调整后用）")
    args = ap.parse_args()

    out_dir = Path(args.out) if args.out else (DATA_DIR / "news" / "backfill")

    if args.reclassify:
        return reclassify_dir(out_dir)

    # ---- 确定日期列表 ----
    if args.dates:
        dates = [d.strip() for d in args.dates.split(",") if d.strip()]
    elif args.start and args.end:
        dates = trade_dates(args.start, args.end)
    else:
        ap.error("必须给 --dates 或 (--start 且 --end)")
        return 2

    if not dates:
        _log("区间内没有交易日，退出。")
        return 0

    _log(f"待处理交易日 {len(dates)} 个：{dates[0]} ~ {dates[-1]}")
    _log(f"输出目录：{out_dir}")
    if args.dry_run:
        for d in dates:
            fp = out_dir / f"news_{_fmt(d)}.jsonl"
            _log(f"  {d} -> {fp.name}{'  [已存在]' if fp.exists() else ''}")
        return 0

    total_in = total_out = 0
    for i, d in enumerate(dates, 1):
        fp = out_dir / f"news_{_fmt(d)}.jsonl"
        if args.resume and fp.exists():
            _log(f"[{i}/{len(dates)}] {d} 已存在，跳过")
            continue
        raw = fetch_day(d, sleep=args.sleep)
        rows = to_news_rows(raw, d)
        write_day(rows, d, out_dir)
        total_in += len(raw)
        total_out += len(rows)
        _log(f"[{i}/{len(dates)}] {d} 抓取 {len(raw)} 条 -> 写入 {len(rows)} 条")
        time.sleep(args.sleep)

    _log(f"\n完成：{len(dates)} 个交易日，共 {total_in} 条原始 / {total_out} 条写入。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
