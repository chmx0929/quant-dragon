"""风险股票池逐日复核。只使用已公告事项，保留生产与补数两条独立证据链。"""

import re
import json
from collections import defaultdict
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd

from online.p01 import roles_risk
from .. import risk_view
from ..peers import load_panel
from ..settings import START, END, OUT, require
from .common import ROOT, table, init, dump, digest

SOURCE = ROOT / "inputs"
DIR = ROOT / "pool"
LEGAL_END = 30
# 排除可明确识别的非证监系统案件。疑似案件仍保留在保守过滤中。
UNRELATED = re.compile(
    "刑事|破产|法院|仲裁|公安|反垄断|经营者集中|检察|民事|诉讼|起诉|纪律审查|盗窃"
)
FINISH = re.compile(
    "结案通知|行政处罚决定书|不予行政处罚|终止调查|撤销立案|调查终结|不予处罚决定"
)
REGULATOR = re.compile("证监|证券监督|派出机构|证券监管")
SUBJECT = re.compile(
    "实控人|实际控制人|控股股东|第一大股东|公司及|公司收到|本公司|公司被"
)
START_CASE = re.compile("立案|涉嫌.{0,16}(?:违法|违规).{0,10}调查|收到.{0,8}调查通知书")
NO_END = re.compile("尚未|仍未|未收到|未结案|未取得|事先告知")


def plus(s, n=1):
    return (datetime.strptime(s, "%Y%m%d") + timedelta(days=n)).strftime("%Y%m%d")


def visible(ann, clock):
    # 00:00 表示发布时间未知，不当作午夜已收到。
    ts = str(clock)
    hhmmss = ts[11:19] if len(ts) >= 19 else ""
    if hhmmss and hhmmss != "00:00:00":
        return (
            max(ann, ts[:10].replace("-", ""))
            if hhmmss <= "20:00:00"
            else plus(max(ann, ts[:10].replace("-", "")))
        )
    return plus(ann)


def case_kind(title, extra):
    if not extra:
        if not roles_risk._relevant(title):
            return 0
        if roles_risk._CLOSE.search(title):
            return -1
        return int("立案" in title)
    explicit = REGULATOR.search(title) is not None
    if not explicit and UNRELATED.search(title):
        return 0
    if not SUBJECT.search(title) and not roles_risk._relevant(title):
        return 0
    if FINISH.search(title) and not NO_END.search(title):
        return -1
    if "不予立案" in title or "未被立案" in title:
        return 0
    return int(bool(START_CASE.search(title)))


def cases(p, news, extra=False):
    active = np.zeros_like(p.valid)
    notes = []
    for code, rows in news.groupby("ts_code"):
        if code not in p.col:
            continue
        state = ""
        trail = ""

        for r in rows.sort_values(["eligible", "ann_date", "title"]).itertuples():
            event = case_kind(r.title, extra)
            if not event:
                continue
            day = r.eligible
            if day > END:
                continue
            if event < 0 and state:
                notes.append((code, state, day, trail, r.title))
                state = ""
            if event > 0 and not state:
                state = day
                trail = r.title
        if state:
            notes.append((code, state, "", trail, ""))
    dates = np.array(p.days)
    for code, first, last, _, _ in notes:
        t = dates.searchsorted(first)
        until = dates.searchsorted(last) if last else p.pos[END] + 1
        active[t:until, p.col[code]] = True
    return active, pd.DataFrame(
        notes, columns=["code", "start", "until", "opening", "closure"]
    )


def unlocks(p, source, lag, latest):
    # 用真实日历而非交易日，按信号日可见性更新。同一批解禁重复披露时另算最近公告。
    n = len(p.days)
    days = np.array(p.days)
    by = defaultdict(list)
    for r in source.itertuples():
        if (
            r.ts_code not in p.col
            or r.ann_date > END
            or not START < r.float_date <= plus(END, LEGAL_END)
        ):
            continue
        by[(p.col[r.ts_code], r.float_date)].append((r.ann_date, r.float_ratio))
    agg = np.zeros((n, len(p.codes)), np.float64)
    exists = np.zeros_like(p.valid)
    unknown = exists.copy()
    for (j, fd), versions in by.items():
        first = days.searchsorted(plus(fd, -LEGAL_END))
        last = days.searchsorted(fd)
        until = last
        for ann, pct in sorted(versions, key=lambda x: x[0], reverse=True):
            t = max(first, days.searchsorted(ann, "right" if lag else "left"))
            if t >= until:
                continue
            exists[t:until, j] = True
            if pd.isna(pct) or (latest and pct <= 0):
                unknown[t:until, j] = True
            else:
                agg[t:until, j] += float(pct)
            if latest:
                until = t
    return (agg >= roles_risk.UNLOCK_MIN_RATIO) | unknown, exists, unknown


def original(p):
    unlock, news = risk_view.snapshot()
    df = pd.DataFrame(news, columns=["ann_date", "ts_code", "title"])
    u = pd.DataFrame(unlock)
    results = {}
    for mode, lag in (("announced", False), ("prior", True)):
        df["eligible"] = df.ann_date.map(plus) if lag else df.ann_date
        c, log = cases(p, df)
        fl, _, _ = unlocks(p, u, lag, False)
        results[mode] = c | fl
        results[mode + "_case"] = c
        results[mode + "_releases"] = fl
    return results


def check_source(p):
    out = {}
    for name in ["special", "float", "notice"]:
        path = SOURCE / (name + ".parquet")
        z = pd.read_csv(
            SOURCE / (name + "_requests.csv"), dtype={"first": str, "last": str}
        )
        require(z["first"].is_unique, "补数任务重复")
        if name == "float":
            require(set(z["first"]) == set(p.codes), "遗漏主板代码")
        if name == "notice":
            require(
                z["first"].tolist()
                == pd.date_range("20180101", END).strftime("%Y%m%d").tolist(),
                "公告日期遗漏",
            )
        out[name] = dict(
            tasks=len(z),
            pages=int(z.pages.sum()),
            raw=int(z.raw.sum()),
            kept=int(z.kept.sum()),
            sha256=digest(path),
        )
    return out


def st_flags(p):
    st = pd.read_parquet(SOURCE / "special.parquet")
    require(
        set(st.trade_date) == set(p.days[p.pos[START] : p.pos[END] + 1]), "ST 日期不全"
    )
    q = st.loc[st.ts_code.isin(p.col)].copy()
    bad = np.zeros_like(p.available)
    t = q.trade_date.map(p.pos).to_numpy(int)
    j = q.ts_code.map(p.col).to_numpy(int)
    bad[t, j] = True
    q = q[p.available[t, j]]
    table(DIR / "st_disagreements.csv", q)
    return bad


def build(p):
    meta = check_source(p)
    s = st_flags(p)
    original_flags = original(p)
    u = pd.read_parquet(SOURCE / "float.parquet")
    require((u.ann_date <= END).all() and u.ts_code.isin(p.col).all(), "补充解禁越界")
    cols = ["ts_code", "ann_date", "float_date"]
    by = u.groupby(cols, sort=True)
    dates = by.agg(
        n=("ts_code", "size"),
        known=("float_ratio", "count"),
        float_share=("float_share", "sum"),
        float_ratio=("float_ratio", "sum"),
    ).reset_index()
    dates.loc[dates.n > dates.known, "float_ratio"] = np.nan
    prior, news = risk_view.snapshot()
    stored = pd.DataFrame(prior).query("ts_code in @p.codes")
    stored = stored[stored.float_date.between(START, plus(END, LEGAL_END))]
    side = dates.merge(
        stored,
        on=cols,
        how="outer",
        suffixes=["", "_cached"],
        indicator=True,
    )
    table(DIR / "release_compare.parquet", side)
    meta["float"].update(
        events=len(dates),
        missing_original=int((side._merge == "left_only").sum()),
        missing_new=int((side._merge == "right_only").sum()),
        duplicate_dates=int(dates.duplicated(["ts_code", "float_date"]).sum()),
        missing_ratio=int(dates.float_ratio.isna().sum()),
    )
    n = pd.read_parquet(SOURCE / "notice.parquet")
    n = n[n.ts_code.isin(p.col)].copy()
    cols = ["ann_date", "ts_code", "title"]
    n["eligible"] = [visible(a, b) for a, b in zip(n.ann_date, n.rec_time, strict=True)]
    n["weekend"] = pd.to_datetime(n.ann_date).dt.weekday >= 5
    old = pd.DataFrame(news, columns=cols)
    old = old[old.ts_code.isin(p.col)]
    n = n.drop_duplicates(cols, keep="first")
    n["new"] = ~pd.MultiIndex.from_frame(n[cols]).isin(pd.MultiIndex.from_frame(old))
    n["action"] = n.title.map(lambda title: case_kind(title, True))
    events = n[n.action != 0]
    table(DIR / "case_events.csv", events)
    meta["notice"].update(
        events=len(events),
        added=int(events.new.sum()),
        weekend_missing=int((events.new & events.weekend).sum()),
        after_2020=int((events.new & (events.ann_date >= "20200101")).sum()),
        weekend_after_2020=int(
            (events.new & events.weekend & (events.ann_date >= "20200101")).sum()
        ),
        early=int((events.ann_date < "20200101").sum()),
        exact_time=int((events.ann_date == events.eligible).sum()),
    )
    masks = dict(original_flags)
    masks["st"] = s
    # 同时保存题名原规则及补全后口径，严版保留原规则的风险排除。
    known, newlog = cases(p, n, True)
    # 保留两套题名判别的风险并集，但在完整公告流中更新结案状态。
    original_titles = n[n.title.str.contains(roles_risk._KW)]
    repaired, standard_log = cases(p, original_titles, False)
    table(DIR / "case_completed_feed.csv", standard_log)
    table(DIR / "case_periods.csv", newlog)
    masks["updated_case"] = known
    masks["updated_release"], masks["any_release"], masks["unknown"] = unlocks(
        p, dates, True, True
    )
    masks["pool"] = masks["prior"] | known | masks["updated_release"] | s
    masks["all"] = masks["pool"] | masks["any_release"]
    masks["repaired"] = known | repaired | s | masks["any_release"]
    masks["repaired_pct"] = known | repaired | s | masks["updated_release"]
    n["eligible"] = n.ann_date
    reported, _ = cases(p, n, True)
    liberal, all_day, _ = unlocks(p, dates, False, True)
    masks["by_date"] = reported | liberal | s | masks["announced"]
    masks["conservative"] = masks["by_date"] | all_day | masks["all"]
    masks["old"] = np.zeros_like(s)
    # 整个宽表按风险事件逐项核对公告日、前一日两套生产筛选。
    grid = pd.read_parquet(OUT / "universe.parquet", columns=["t", "j"])
    prod = pd.read_csv(OUT / "risk_view/cuts.csv")
    for name in ("announced", "prior"):
        blocked = masks[name][grid.t.to_numpy(int), grid.j.to_numpy(int)]
        gold = grid.index.isin(prod[prod.scenario == name].rid)
        require(
            np.array_equal(blocked, gold),
            f"{name} 与逐日风险入口差异 {np.sum(blocked != gold)}",
        )
    all_counts = []
    for t in range(p.pos[START], p.pos[END] + 1):
        eligible = p.available[t]
        counts = {key: int(np.sum(m[t] & eligible)) for key, m in masks.items()}
        all_counts.append(dict(day=p.days[t], start=int(eligible.sum()), **counts))
    counts = pd.DataFrame(all_counts)
    table(DIR / "daily.csv", counts)
    meta["stock_days"] = {x: int(counts[x].sum()) for x in counts if x != "day"}
    require(not (masks["pool"] & ~masks["all"]).any(), "严版风险掩码错误")
    target = DIR / "flags.npz"
    np.savez_compressed(target, days=np.array(p.days), codes=np.array(p.codes), **masks)
    meta["sha256"] = digest(target)
    dump(DIR / "quality.json", meta)
    return meta


def load(p):
    z = DIR / "flags.npz"
    manifest = json.loads((DIR / "quality.json").read_bytes())
    require(manifest["sha256"] == digest(z), "风险矩阵快照变化")
    with np.load(z, allow_pickle=False) as d:
        require(
            np.array_equal(d["days"], p.days) and np.array_equal(d["codes"], p.codes),
            "风险与价格顺序不符",
        )
        return SimpleNamespace(
            **{k: d[k] for k in d.files if k not in ("days", "codes")}
        )


def main():
    init()
    p, _ = load_panel()
    meta = build(p)
    print(meta)


if __name__ == "__main__":
    main()
