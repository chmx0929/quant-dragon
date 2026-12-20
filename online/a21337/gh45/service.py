"""GH45 正式入口。按上海时钟串行执行，晨核先落盘，飞书回读后另存确认。"""

from __future__ import annotations

from datetime import datetime

from filelock import FileLock

from config import a21337_gh45 as cfg
from .. import provider as src, service as historical, snapshot
from ..archive import executable
from ..provider import check
from . import chain, closing, journal, morning, seed


def window(kind, day, stamp):
    src.date(day)
    check(
        day >= cfg.EFFECTIVE and stamp.strftime("%Y%m%d") == day,
        "只允许 GH45 生效日起的上海当日",
    )
    historical.window(kind, day, stamp)


def locked(cache):
    cache.mkdir(exist_ok=True, parents=True)
    return FileLock(str(cache / "operations.lock"), timeout=5)


def replay(day, live=src.LIVE, cache=src.CACHE):
    """交接前的回放仍用历史算法。18 日由 GH45 回放并核验 v4 的同日原件。"""
    src.date(day)
    if day < cfg.FIRST_RUN:
        return historical.replay(day, live, cache)
    if day == cfg.FIRST_RUN:
        historical.replay(day, live, cache)
    state = chain.inspect(live, cache, through=day)
    data = dict(state.last)
    data.update(kind="replay", mode="replay", source_sha256=data.pop("sha256"))
    return data


def audit(*, live=src.LIVE, cache=src.CACHE):
    old = historical.audit(live=live, cache=cache)
    days = journal.files(live)
    state = chain.inspect(live, cache, full=True)
    check(
        days == journal.files(live)
        and state.status() == chain.inspect(live, cache).status(),
        "离线核验期间档案发生变化",
    )
    book = state.last["account"]
    return dict(
        action="audit",
        rule=cfg.RULE_PROFILE,
        fingerprint=cfg.FINGERPRINT,
        offline=True,
        replayed=len(state.plans),
        last_record=days[-1],
        performance=chain.performance(state.plans),
        model_nav=book["nav"],
        held=[dict(wallet=p["wallet"], code=p["code"]) for p in book["positions"]],
        closed=book["closed"],
        won=book["won"],
        legacy=dict(
            rule=old["rule"],
            last_plan=old["last_plan"],
            verified_plans=old["verified_plans"],
            handoff_sha256=cfg.HANDOFF_SHA,
        ),
        **state.status(),
    )


def execute(
    kind,
    day,
    *,
    preview=False,
    publish=None,
    cache=src.CACHE,
    live=src.LIVE,
    now=None,
    pro=None,
):
    clock = now or (lambda: datetime.now(src.SH))
    window(kind, day, clock())
    path = journal.path(live, kind, day)

    def timely(record):
        stamp = clock()
        window(kind, day, stamp)
        if kind == "morning" and executable(record):
            journal.check_stamp(record, stamp)
            check(preview or publish is not None, "可执行晨核禁止跳过飞书回读")

    with locked(cache):
        window(kind, day, clock())
        state = chain.inspect(live, cache, latest=True)
        if path.exists():
            data = journal.read(live, kind, day)
            check(
                (kind == "plan" and data == state.last)
                or (kind == "morning" and data == state.morning),
                "只可重试当日最新档案，不得补发已结算晨核",
            )
            timely(data)
        else:
            pro = pro if pro is not None else src.client()
            cal = src.calendar(pro, day)
            if cal is None:
                return dict(kind="closed", date=day, rule=cfg.RULE_PROFILE)
            last = state.last
            check(
                cal["day"] == day == last["next_day"]
                and cal["previous"] == last["date"],
                "交易日缺前序或旧版交接不一致，禁止跨日运行",
            )
            if kind == "morning":
                check(
                    not journal.path(live, "plan", day).exists(), "不能补建已结算日晨核"
                )
                result = morning.review(pro, cal, last, cache, save=not preview)
            else:
                index = seed.index_rows(pro, [day])[day]
                x = snapshot.collect(pro, cal, cache, previous=last)
                result, groups, screen = closing.calculate(
                    cal, x, last, state.morning, state.proof, state.context, index
                )
                if not preview:
                    closing.evidence(cache, day, groups, screen, index, save=True)
            stamp = clock()
            data = {**journal.header(kind, day, last, stamp), **result}
            timely(data)
            journal.validate(data, kind, day)
            journal.link(data, last)
            if not preview:
                if kind == "morning":
                    morning.verify(cache, last, data)
                else:
                    chain.movement(
                        last, data, state.morning, state.proof, state.context
                    )
                    chain.replay_plan(
                        cache, data, last, state.morning, state.proof, state.context
                    )
                timely(data)
                data = journal.commit(live, data)
        if preview:
            return {**data, "mode": "preview"}
        timely(data)
        if publish is not None:
            returned = publish(data)
            check(returned == data["sha256"], "飞书缺少本次档案回读确认")
            if kind == "morning" and executable(data):
                stamp = clock()
                window(kind, day, stamp)
                journal.confirm(live, data, stamp, clock)
        return data


def sync(kind, day, publish, *, live=src.LIVE, cache=src.CACHE):
    """只补写现有凭据，不执行行情采集、不认可补写为晨核回读。"""
    src.date(day)
    check(day <= datetime.now(src.SH).strftime("%Y%m%d"), "禁止同步未来日期")
    with locked(cache):
        data = journal.read(live, kind, day)
        chain.inspect(live, cache, latest=True)
        if kind == "plan":
            replay(day, live, cache)
        check(publish(data) == data["sha256"], "飞书补表回读失败")
        return dict(
            action="sync",
            kind=kind,
            date=day,
            mode="audit",
            sha256=data["sha256"],
            note="仅同步已有模型档案，未授权委托或追认晨核",
        )
