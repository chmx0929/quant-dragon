"""按生效日补全退市整理标志。首跑原件不改，修正只用于独立核对及后续滚动窗口。"""

from __future__ import annotations

import json
from datetime import datetime
import pandas as pd

from config import a21337_gh45 as cfg
from .. import labels, model, provider as src, risk, snapshot
from ..archive import hash_record
from ..provider import check
from . import market, seed, strategy


def calendar(names, master, days):
    """整理期取当时已公告的更名区间，不能用退市时的简称排除整个历史。"""
    result = {}
    for code, rows in names.items():
        for row in rows:
            check(
                code == row["ts_code"] and row["start_date"] <= cfg.FIRST_RUN,
                "历史更名错股或越界",
            )
            if "退" not in row["name"]:
                continue
            first, end, known = row["start_date"], row["end_date"], row["ann_date"]
            check(
                known
                and src.date(known) <= src.date(first)
                and (not end or src.date(first) <= src.date(end)),
                "整理期公告或生效日异常",
            )
            out = master.at[code, "delist_date"]
            for day in days:
                if first <= day and (not end or day <= end) and (not out or day < out):
                    result.setdefault(day, []).append(code)
    return {d: sorted(set(v)) for d, v in sorted(result.items())}


def additions(master, day, quotes):
    """主档在本日可见的警示简称，同时保留到未来的同群与成交额窗口。"""
    active = master.list_date.le(day) & (
        master.delist_date.eq("") | master.delist_date.gt(day)
    )
    names = master.index[active & master.name.str.contains("退|ST", case=False)]
    return sorted(set(names) - set(quotes.index[quotes.st.eq(True)]))


def apply(raw, restricted):
    return {
        day: seed.restrict(frame, restricted.get(day)) for day, frame in raw.items()
    }


def roll(restricted, rows, day, codes):
    """原始行情每次承接 95 日，只携带这段内额外的股票资格排除信息。"""
    days = [v["day"] for v in rows[-(cfg.base.HISTORY_DAYS - 1) :]]
    check(days[-1] == day and codes == sorted(set(codes)), "滚动资格日期或股票清单异常")
    status = {**restricted, day: codes}
    return {d: status[d] for d in days if status.get(d)}


def recompute(cache, base, first, source):
    """逐项复算补充证据。只接受不改变首跑门槛结果、信号、资金与承接的历史修正。"""
    day = cfg.FIRST_RUN
    check(
        source["asof"] == day
        and source["plan"] == cfg.FIRST_SHA == first["sha256"]
        and source["source"] == "Tushare.namechange"
        and source["sha256"]
        == hash_record({k: v for k, v in source.items() if k != "sha256"})
        and datetime.fromisoformat(source["created_at"])
        >= datetime.fromisoformat(first["created_at"]),
        "退市整理历史来源与首跑绑定失败",
    )
    raw, _ = seed.load_source(cache)
    cal, x = snapshot.reopen(cache, day)
    master = pd.concat(
        [x.master, pd.DataFrame(raw["older"]).set_index("ts_code")]
    ).sort_index()
    expected = master.index[master.name.str.contains("退") | master.delist_date.ne("")]
    check(
        sorted(source["observations"]) == sorted(expected) and master.index.is_unique,
        "整理期历史主档不完整",
    )
    restricted = calendar(source["observations"], master, sorted(raw["quotes"]))
    corrected = seed.build(cache, restricted=restricted)
    check(
        all(
            hash_record(corrected[k]) == hash_record(v)
            for k, v in base.items()
            if k != "rows"
        ),
        "修正影响初始机会窗口、指数或首日观测，停止承接",
    )
    changes = {}
    removed = 0
    for old, new in zip(base["rows"], corrected["rows"], strict=True):
        if old == new:
            continue
        d = old["day"]
        check(
            d == new["day"] and d in restricted and new["pool"] <= old["pool"],
            "修正市场截面错日或越界",
        )
        changes[d] = new
        removed += old["pool"] - new["pool"]
    # 以下是对已封存截面的反事实比对，不能产生新计划、调拨资金或发出委托。
    prices = apply(x.prices, restricted)
    panel = model.build(cal, prices, x.master, x.limits, anchors=x.earlier)
    groups = labels.describe(panel)
    baseline = json.loads(
        (cache / cfg.VERSION / "evidence" / day / "groups.json").read_bytes()
    )
    check(hash_record(baseline) == first["groups_sha256"], "首跑原同群证据缺失或变动")
    changed_groups = sorted(
        k for k in set(baseline) | set(groups) if baseline.get(k) != groups.get(k)
    )
    regime = market.factors([*corrected["rows"], corrected["first_row"]], panel.market)
    q = prices[day].reindex(panel.codes)
    conflicts = model.price_conflicts(
        panel,
        *(
            q[k].to_numpy(float)
            for k in ("pre_close", "low", "high", "down_limit", "up_limit")
        ),
    )
    choice = strategy.select(
        panel, regime, risk.screen(x.feed)["blocked"], conflicts, prices, groups
    )
    unchanged = all(
        regime[k] == first["regime"][k]
        for k in ("mature", "m1", "m2", "m5", "m7", "skip", "calm", "cut", "board5")
    )
    check(
        unchanged
        and panel.market == first["market"]
        and not first["orders"]
        and not first["has_sell"]
        and choice["signal"] == first["signal"] is None
        and {**choice["funnel_counts"], "final": 0} == first["funnel_counts"]
        and all(
            choice[k] == first[k]
            for k in (
                "side",
                "branch",
                "original_gate",
                "mature_gate",
                "market_gate",
                "funnel_stocks",
                "conflicts",
                "reason",
            )
        ),
        "退市整理修正影响原信号、开仓或待卖，停止承接",
    )
    return dict(
        original_seed=hash_record(base),
        original_plan=first["sha256"],
        effective=cfg.EFFECTIVE,
        observations=changes,
        reduced_pool=removed,
        regime=regime,
        restricted=roll(
            restricted,
            [*corrected["rows"], corrected["first_row"]],
            day,
            additions(x.master, day, prices[day]),
        ),
        changed_groups=changed_groups,
        groups_sha256=hash_record(groups),
        funnel_counts=first["funnel_counts"],
        funnel_stocks=choice["funnel_stocks"],
    )


def read(cache):
    path = seed.directory(cache) / "eligibility.json"
    check(path.is_file(), "缺少 GH45 整理期补充证据，不得沿用旧市场窗口")
    doc = json.loads(path.read_bytes())
    digest = doc.pop("sha256", None)
    check(
        digest == cfg.ELIGIBILITY_SHA == hash_record(doc)
        and doc["adjustment"]["original_plan"] == cfg.FIRST_SHA
        and doc["adjustment"]["effective"] == cfg.EFFECTIVE,
        "GH45 整理期补充证据校验失败",
    )
    return doc


def forward(cache, base, first, context, *, verify):
    """18 日先按原件核准，再以独立校验的市场观察承接 21 日。"""
    doc = read(cache)
    delta = doc["adjustment"]
    check(
        delta["original_seed"] == first["bootstrap_sha256"] == hash_record(base),
        "整理期修正引用错误底稿",
    )
    if verify:
        check(
            hash_record(recompute(cache, base, first, doc["source"]))
            == hash_record(delta),
            "整理期补充核验不能从原行情重现",
        )
    return dict(
        context,
        rows=[delta["observations"].get(v["day"], v) for v in context["rows"]],
        restricted=delta["restricted"],
    )
