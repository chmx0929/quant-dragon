"""读取交接历史、检验市场面板，并获取常规日的上证指数。首跑底稿仅允许离线复算。"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from config import a21337_gh45 as cfg
from .. import anchors, model, provider as src, risk, snapshot
from ..archive import hash_record
from ..provider import check
from . import market

DAY = cfg.FIRST_RUN
NEED = cfg.PANEL_ROWS + cfg.PREHEAT


def index_rows(pro, sessions):
    first, last = sessions[0], sessions[-1]
    data = src.query(
        pro,
        "index_daily",
        "ts_code,trade_date,close,pre_close",
        ts_code="000001.SH",
        start_date=first,
        end_date=last,
    ).sort_values("trade_date")
    check(
        data.trade_date.tolist() == sessions and data.ts_code.eq("000001.SH").all(),
        "上证指数日历缺口、重复或错码",
    )
    return {
        r.trade_date: dict(
            day=r.trade_date,
            code=r.ts_code,
            close=float(r.close),
            pre_close=float(r.pre_close),
        )
        for r in data.itertuples()
    }


def directory(cache):
    return cache / cfg.VERSION / "seed"


def load_source(cache):
    path = directory(cache) / "source.json"
    check(path.is_file(), "缺少 GH45 初始行情底稿")
    data = json.loads(path.read_bytes())
    proof = data.pop("sha256", None)
    days = data["sessions"]
    check(
        data["asof"] == DAY
        and data["origin"] == cfg.HANDOFF_INPUT_SHA
        and proof == hash_record(data)
        and len(days) >= NEED + cfg.base.LISTED_MIN_DAYS + 1
        and days[-1] == DAY
        and sorted(set(days)) == days
        and sorted(data["quotes"]) == sorted(data["index"]) == days[-NEED:]
        and sorted(data["limits"]) == days[-cfg.ACTIVITY - 1 :],
        "GH45 市场预热原件不完整",
    )
    return data, proof


def restrict(frame, codes):
    """将当日已知但 ST 表未列明的退市整理等状态并入资格，不写回原始行情。"""
    if not codes:
        return frame
    view = frame.copy()
    view.loc[view.index.isin(codes), "st"] = True
    return view


def history(data, cache, master, *, restricted=None):
    """每日只用该日以前已上市且尚未退市的证券。近期截面还与正式选股引擎交叉核对。"""
    extra = pd.DataFrame(data["older"])
    if len(extra):
        master = pd.concat([master, extra.set_index("ts_code")]).sort_index()
    check(master.index.is_unique, "市场预热主档重复")
    prior = {}
    days = data["sessions"]
    start = len(days) - NEED
    rows = []
    history = []
    window = {}
    active = {}
    for i in range(start, len(days)):
        day = days[i]
        original = src.quote(None, day, cache, expected=data["quotes"][day])
        if restricted:
            original = restrict(original, restricted.get(day))
        if i >= len(days) - cfg.ACTIVITY - 1 - cfg.base.HISTORY_DAYS:
            window[day] = original
        frame = original.reindex(master.index)
        frame["day"] = day
        adj = (frame.close * frame.adj_factor).to_numpy(float)
        listed = master.list_date.le(days[i - cfg.base.LISTED_MIN_DAYS]).to_numpy()
        live = (master.delist_date.eq("") | master.delist_date.gt(day)).to_numpy()
        st = frame.st.eq(True).to_numpy()
        if day == DAY:
            st |= master.name.str.contains("ST|退", case=False).to_numpy()
        suitable = listed & live & ~st
        price = np.isfinite(adj)
        halt = frame.halted.eq(True).to_numpy()
        upper = frame.up_limit.to_numpy(float)
        lower = frame.down_limit.to_numpy(float)
        usable = (
            price
            & suitable
            & np.isfinite(upper + lower)
            & (lower > 0)
            & (upper > lower)
            & (upper < 99999)
        )
        if i >= start + cfg.PREHEAT:
            check(
                not (suitable & ~price & ~halt).any(), "市场历史存在未说明缺价 " + day
            )
        amount = frame.amount.to_numpy(float)
        if i >= start + cfg.PREHEAT:
            check(
                np.isfinite(amount[usable]).all() and np.all(amount[usable] > 0),
                "市场历史成交额缺失 " + day,
            )
        history.append((adj, float(amount[usable].sum())))
        if i < start + cfg.PREHEAT:
            _, prior = market.flow(
                master.index.to_numpy(), usable & ~halt, market.bars(frame), prior
            )
            continue
        past = np.mean([e[0] for e in history[-21:-1]], axis=0)
        with np.errstate(divide="ignore", invalid="ignore"):
            over = (adj / past - 1) * 100 > cfg.base.MA_ZERO_TOL
        m = dict(
            advance=float(np.mean(frame.pct_chg.to_numpy(float)[usable] > 0)),
            above20=float(np.mean(over[usable])),
            market_vol=history[-1][1] / float(np.mean([e[1] for e in history[-11:-1]])),
        )
        if day in data["limits"]:
            limits = pd.DataFrame(data["limits"][day]).set_index("ts_code")
            m.update(src.sentiment(original, limits))
            active[day] = m
        row, prior = market.daily(
            day, frame, usable & ~halt, m, data["index"][day], prior
        )
        rows.append(row)
        if i == len(days) - 2:
            runs = dict(prior)
    check(len(rows) == cfg.PANEL_ROWS, "GH45 初始面板长度不符")
    return rows, runs, active, window


def retrospective(data, cache, actual, active, window):
    """只为首个 20 日活跃窗口寻找突破入围证据，不创建历史计划或填充交易史。

    起点之前没有当晚封存的风险裁决。以 18 日可见排除集加历史已披露解禁作保守复核，
    只采用门前与复核后都存在的突破机会。领涨涉及首名动量，缺时点证据时不作推断。
    """
    sessions = data["sessions"]
    blocked = set(risk.screen(actual.feed)["blocked"])
    # 不把历史时点未知的案例解除带到初始活跃窗口。
    blocked.update(row[0] for row in risk.resource("risk")["cases"])
    blocked.update(row[0] for row in risk.resource("prior")["pending"])
    blocked.update(
        row[0]
        for row in risk.resource("risk")["windows"]
        if row[1] <= DAY and row[2] >= sessions[-1 - cfg.ACTIVITY]
    )
    blocked.update(row[0] for row in data["releases"])
    observations = []
    for i in range(len(sessions) - cfg.ACTIVITY - 1, len(sessions) - 1):
        d = sessions[i]
        m = active[d]
        leg, passed = model.branch(m)
        possible = (
            passed
            if leg.buy == cfg.BREAKOUT
            else m["limit_up"] >= cfg.base.LIMIT_UP_MIN
        )
        evidence = dict(
            day=d, branch=leg.buy, market_possible=bool(possible), present=False
        )
        if possible:
            check(leg.buy == cfg.BREAKOUT, "预热期存在需独立核验动量的领涨日 " + d)
            dates = sessions[: i + 1]
            cal = dict(day=d, previous=dates[-2], next=sessions[i + 1], sessions=dates)
            raw = {k: window[k] for k in dates[-cfg.base.HISTORY_DAYS :]}
            master = actual.master[actual.master.list_date.le(d)].copy()
            # 名称取自后续主档，不用于识别旧日 ST。历史状态只从当日清单读取。
            master["name"] = ""
            anchors_prior = {}
            for code in anchors.required(cal, raw, master):
                for k in reversed(sessions[-NEED : i - cfg.base.HISTORY_DAYS + 1]):
                    q = src.quote(None, k, cache, expected=data["quotes"][k])
                    if code in q.index and np.isfinite(q.at[code, "close"]):
                        anchors_prior[code] = dict(
                            code=code,
                            before=next(iter(raw)),
                            last_trade=k,
                            close=float(q.at[code, "close"]),
                            adj_factor=float(q.at[code, "adj_factor"]),
                        )
                        break
            limits = pd.DataFrame(data["limits"][d]).set_index("ts_code")
            p = model.build(cal, raw, master, limits, anchors=anchors_prior)
            check(model.branch(p.market) == (leg, True), "预热突破市场门复算不一致")
            _, _, before = model.rank(p.features, p.valid, leg)
            winner, _, after = model.rank(
                p.features, p.valid & ~np.isin(p.codes, list(blocked)), leg
            )
            check(
                bool(before["technical"]) == bool(after["technical"]),
                "突破机会存在性无法确认 " + d,
            )
            evidence.update(
                present=winner >= 0,
                before=before["technical"],
                after=after["technical"],
                witness=str(p.codes[winner]) if winner >= 0 else "",
            )
        observations.append(evidence)
    return observations


def build(cache, *, restricted=None):
    data, proof = load_source(cache)
    cal, x = snapshot.reopen(cache, DAY)
    check(
        x.checksum == cfg.HANDOFF_INPUT_SHA
        and data["sessions"][-len(cal["sessions"]) :] == cal["sessions"],
        "预热与原件日期不符",
    )
    rows, runs, active, window = history(data, cache, x.master, restricted=restricted)
    obs = retrospective(data, cache, x, active, window)
    # 老窗口只证明近期有无机会，不导入历史选股成交额，也不导入任何一次买卖。
    memory = dict(recent=[[v["day"], v["present"]] for v in obs], amounts=[])
    return dict(
        source_sha256=proof,
        asof=DAY,
        rows=rows[:-1],
        runs=runs,
        observation=obs,
        memory=memory,
        first_row=rows[-1],
        index=data["index"][DAY],
    )


def read(cache, *, verify=False):
    path = directory(cache) / "warm.json"
    check(path.is_file(), "缺少 GH45 市场底稿")
    data = json.loads(path.read_bytes())
    sha = data.pop("sha256", None)
    check(
        data["asof"] == DAY
        and sha == hash_record(data)
        and data["source_sha256"] == load_source(cache)[1],
        "GH45 市场底稿摘要不符",
    )
    if verify:
        check(sha == hash_record(build(cache)), "GH45 初始历史不能从原行情复算")
    return data, sha
