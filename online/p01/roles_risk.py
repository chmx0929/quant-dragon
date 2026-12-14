"""P01 选股池风险排除：未来解禁与证监会未结案。

数据由 scripts/fetch_risk_data.py 全量拉取，roles_run 在每日收盘选股前增量刷新。
只使用信号日收盘前已公告的信息：share_float 的 ann_date 与公告 ann_date。
"""

from __future__ import annotations

import json
import pickle
import re
from datetime import datetime, timedelta
from pathlib import Path

from config import roles_online as rule
from .roles_data import ROOT

RISK_DIR = ROOT / "data" / "risk"
SHARE_FLOAT = RISK_DIR / "share_float.pkl"
CSRC_NEWS = RISK_DIR / "csrc_news.pkl"
STATE = RISK_DIR / "state.json"

# 未来 30 个自然日内、解禁比例达到 1% 才排除；10 万/0.01% 级小额解禁不误杀。
UNLOCK_WINDOW_DAYS = rule.UNLOCK_WINDOW_DAYS
UNLOCK_MIN_RATIO = rule.UNLOCK_MIN_RATIO
RISK_EFFECTIVE_DATE = rule.RISK_EFFECTIVE_DATE
LABEL = "排除未来30个自然日内解禁（比例≥1%或未披露）或公司/控股股东/实控人证监会未结案的股票"

_KW = re.compile("立案|调查|结案|行政处罚|处罚决定|事先告知|监管措施|警示函|公开谴责|通报批评|监管函|撤销|终止")
_CLOSE = re.compile("结案|行政处罚决定书|不予行政处罚|终止调查|撤销立案|调查终结")
_OWN_CASE = re.compile("控股股东|实际控制人|公司收到|公司及|公司关于|持股5%以上股东|股东")
_NOT_OWN = re.compile("董事|监事|高级管理人员|高管|子公司|员工持股|回购|募集资金|股东大会|法律意见")

_CACHE = {}

def _load(path, default):
    try:
        mtime = path.stat().st_mtime_ns
        hit = _CACHE.get(path)
        if hit and hit[0] == mtime:
            return hit[1]
        data = pickle.loads(path.read_bytes())
        _CACHE[path] = (mtime, data)
        return data
    except (OSError, ValueError, EOFError):
        return default


def _read_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(value):
    RISK_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE)


def _merge_share(rows, new_rows):
    seen = {
        (str(r.get("ts_code")), str(r.get("ann_date")), str(r.get("float_date")))
        for r in rows
    }
    grouped = {}
    for r in new_rows:
        key = (str(r.get("ts_code")), str(r.get("ann_date")), str(r.get("float_date")))
        item = grouped.setdefault(key, dict(ts_code=key[0], ann_date=key[1], float_date=key[2], float_share=0.0, float_ratio=0.0))
        item["float_share"] += float(r.get("float_share") or 0)
        item["float_ratio"] += float(r.get("float_ratio") or 0)
    for key, item in grouped.items():
        if key not in seen:
            rows.append(item)
            seen.add(key)
    rows.sort(key=lambda r: (str(r.get("float_date")), str(r.get("ts_code")), str(r.get("ann_date"))))
    return rows


def refresh(day, pro):
    """收盘后、选股前增量拉取当日公告：解禁预案与证监会公告。"""
    RISK_DIR.mkdir(parents=True, exist_ok=True)
    rows = _load(SHARE_FLOAT, [])
    df = pro.share_float(ann_date=day)
    incoming = []
    for r in df.itertuples(index=False):
        incoming.append(
            dict(
                ts_code=str(r.ts_code),
                ann_date=str(r.ann_date),
                float_date=str(r.float_date),
                float_share=float(getattr(r, "float_share", 0) or 0),
                float_ratio=float(getattr(r, "float_ratio", 0) or 0),
                holder_name=str(getattr(r, "holder_name", "") or ""),
                share_type=str(getattr(r, "share_type", "") or ""),
            )
        )
    rows = _merge_share(rows, incoming)
    SHARE_FLOAT.write_bytes(pickle.dumps(rows))

    events = _load(CSRC_NEWS, [])
    seen = set(events)
    df = pro.anns_d(ann_date=day)
    for r in df.itertuples(index=False):
        title = str(getattr(r, "title", "") or "")
        if _KW.search(title):
            item = (str(day), str(getattr(r, "ts_code", "") or ""), title)
            if item not in seen:
                events.append(item)
                seen.add(item)
    events.sort()
    CSRC_NEWS.write_bytes(pickle.dumps(events))
    _write_state(
        dict(
            day=day,
            share_float_as_of=day,
            csrc_as_of=day,
            share_float_events=len(rows),
            csrc_events=len(events),
        )
    )
    return dict(day=day, share_float_events=len(rows), csrc_events=len(events))


def _add_days(day, n):
    return (datetime.strptime(day, "%Y%m%d") + timedelta(days=n)).strftime("%Y%m%d")


def _relevant(title):
    """公司/控股股东/实控人/主要股东的证监会案件；董事、子公司、员工持股等不误杀。"""
    if _NOT_OWN.search(title) and not re.search("控股股东|实际控制人|公司收到|公司及", title):
        return False
    return True


def _news_by_code(events):
    out = {}
    for dt, c, title in events:
        out.setdefault(c, []).append((dt, title))
    return out


def _csrc_open(events, day, code, by_code=None):
    opened = None
    if by_code is None:
        by_code = _news_by_code(events) if isinstance(events, list) else events
    rows = by_code.get(code, [])
    for dt, title in rows:
        if dt > day:
            break
        if not _relevant(title):
            continue
        if _CLOSE.search(title):
            opened = None
        elif "立案" in title:
            if opened is None:
                opened = dt
    return opened


def flags(day, codes):
    """返回当日风险排除结果；数据不覆盖 day 时 available=False。"""
    state = _read_state()
    sf = _load(SHARE_FLOAT, [])
    news = _load(CSRC_NEWS, [])
    as_of = min(state.get("share_float_as_of", ""), state.get("csrc_as_of", ""))
    if not as_of or as_of < day:
        # 回退：以事件中最大公告日判断是否覆盖历史日
        sf_last = max((r.get("ann_date", "") for r in sf), default="")
        news_last = max((e[0] for e in news), default="")
        if not sf_last or not news_last or min(sf_last, news_last) < day:
            return dict(available=False, cuts={}, day=day, as_of=as_of or None, window=UNLOCK_WINDOW_DAYS, min_ratio=UNLOCK_MIN_RATIO)
        as_of = min(sf_last, news_last)
    if day < RISK_EFFECTIVE_DATE:
        return dict(available=True, cuts={}, day=day, as_of=as_of, window=UNLOCK_WINDOW_DAYS, min_ratio=UNLOCK_MIN_RATIO, active=False)
    end = _add_days(day, UNLOCK_WINDOW_DAYS)
    codeset = set(codes)
    by_code = _news_by_code(news)
    unlocks = {}
    for r in sf:
        c = r.get("ts_code")
        if c not in codeset or r.get("ann_date", "") > day:
            continue
        fd = str(r.get("float_date", ""))
        if not (day < fd <= end):
            continue
        item = unlocks.setdefault(c, dict(ratio=0.0, shares=0.0, dates=[], unknown=False))
        try:
            ratio = float(r.get("float_ratio"))
        except (TypeError, ValueError):
            ratio = float("nan")
        if ratio != ratio:
            item["unknown"] = True
        else:
            item["ratio"] += ratio
        item["shares"] += float(r.get("float_share") or 0)
        if fd not in item["dates"]:
            item["dates"].append(fd)
    cuts = {}
    for c in codeset:
        reasons = []
        u = unlocks.get(c)
        if u and (u["unknown"] or u["ratio"] >= UNLOCK_MIN_RATIO):
            pct = "比例未披露" if u["unknown"] else f"{u['ratio']:.2f}%"
            reasons.append("解禁" + "/".join(sorted(u["dates"])) + " " + pct)
        opened = _csrc_open(by_code, day, c, by_code=by_code)
        if opened:
            reasons.append(f"证监会未结案({opened})")
        if reasons:
            cuts[c] = reasons
    return dict(available=True, cuts=cuts, day=day, as_of=as_of, window=UNLOCK_WINDOW_DAYS, min_ratio=UNLOCK_MIN_RATIO, active=True)


def snapshot(day, codes):
    """写入 rec 的摘要。"""
    x = flags(day, codes)
    return dict(
        available=x["available"],
        effective_date=RISK_EFFECTIVE_DATE,
        active=bool(x.get("active", day >= RISK_EFFECTIVE_DATE)),
        day=day,
        as_of=x["as_of"],
        window_days=UNLOCK_WINDOW_DAYS,
        min_ratio=UNLOCK_MIN_RATIO,
        n_excluded=len(x["cuts"]),
        excluded=[dict(code=c, reasons=r) for c, r in sorted(x["cuts"].items())],
    )
