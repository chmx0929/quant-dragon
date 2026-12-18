"""按上海交易日运行模拟账户。先封存本地档案，远端同步只使用同一份档案。"""

from __future__ import annotations

from datetime import datetime
import json
from filelock import FileLock

from config import a21337 as cfg
from . import archive, checks, portfolio, preopen, snapshot, scorecard, sizing
from . import provider as src


def window(kind, day, now):
    src.date(day)
    src.check(
        now.tzinfo is not None and now.utcoffset() == src.SH.utcoffset(now),
        "执行时间必须使用上海时区",
    )
    if kind == "morning":
        src.check(
            day == now.strftime("%Y%m%d") and day >= cfg.EFFECTIVE,
            "只处理生效日起的上海当日，历史查验请用 replay",
        )
    else:
        src.check(
            day == now.strftime("%Y%m%d")
            and (day >= cfg.EFFECTIVE or day == cfg.FIRST_RUN),
            "只处理生效日或首次运行日的上海当日，历史查验请用 replay",
        )
    clock = now.strftime("%H%M%S")
    if kind == "morning":
        src.check(
            "090000" <= clock < "092500",
            "晨核仅限上海时间 09:00 起至 09:25 前，禁止事后补放行",
        )
    else:
        src.check(
            kind == "plan" and clock >= "200000", "正式计划须等上海时间 20:00 以后"
        )


def header(kind, cal, prior, now):
    return dict(
        kind=kind,
        date=cal["day"],
        algo=cfg.ALGO,
        rule=cfg.RULE_PROFILE,
        fingerprint=cfg.FINGERPRINT,
        mode="model",
        created_at=now.isoformat(timespec="seconds"),
        previous=prior["date"],
        previous_sha256=prior["sha256"],
    )


def morning_check(pro, cal, last, cache, *, save=False):
    checks.state(last)
    return preopen.review(pro, cal, last, cache, save=save)


def morning_receipt(live, day, last):
    if not archive.address(live, "morning", day).exists():
        return None
    receipt = archive.read(live, "morning", day)
    checks.receipt(last, receipt)
    return receipt


def close_plan(cal, inputs, last, receipt, cache, *, live, save=False, first_run=False):
    day = cal["day"]
    v4 = first_run or day >= cfg.EFFECTIVE
    checks.state(last)
    if receipt is not None:
        checks.receipt(last, receipt)
        preopen.verify(cache, receipt)
    proof = archive.dispatch(live, day, receipt)
    unconfirmed = archive.executable(receipt) and proof is None
    # 已封存晨核可能在随后写表时出错或超时。收盘不能倒推那天曾可执行。
    account, events = portfolio.reconcile(
        day,
        last,
        None if unconfirmed else receipt,
        inputs.prices[day],
        inputs.execution["matched"],
    )
    if v4:
        history = sizing.advance(last, day, events, account)
        decision, groups, risks = snapshot.calculate(
            cal, inputs, account, history=history
        )
    else:
        decision, groups, risks = snapshot.calculate(cal, inputs, account)
    if save:
        folder = cache / "snapshot" / day
        groups_name, screen_name = (
            ("groups_v4.json", "screen_v4.json")
            if first_run
            else ("groups.json", "screen.json")
        )
        src.store(folder / groups_name, groups)
        src.store(folder / screen_name, risks)
    if unconfirmed:
        decision["warning"] = (
            "晨核已封存，缺截止前发布回读凭据。模型取消新买，原待卖延续，"
            "请先核对实际持仓和委托。" + decision["warning"]
        )
    elif receipt is None and (last["has_buy"] or last["has_sell"]):
        decision["warning"] = (
            "本日无晨核，取消新增，原待卖延续。请人工核对持仓。" + decision["warning"]
        )
    return dict(
        **decision,
        signal_day=day,
        next_day=cal["next"],
        account=account,
        events=events,
        morning_sha256=receipt["sha256"] if receipt else None,
        dispatch_sha256=proof,
        groups_sha256=archive.hash_record(groups),
        screen_sha256=archive.hash_record(risks),
    )


def replay(day, live=src.LIVE, cache=src.CACHE):
    """离线复核只读历史输入。交接日的新方案试算不能替代已发布的空仓计划。"""
    cal, inputs = snapshot.reopen(cache, day)
    if day == cfg.ORIGIN:
        archive.handoff(live)
        account = portfolio.empty()
        result = snapshot.calculate(cal, inputs, account)[0]
        result.update(
            account=account,
            events=[],
            next_day=cal["next"],
            signal_day=day,
            warning="交接日离线试算，实际沿用已锁定空仓，不可补发或交易",
        )
        rule = cfg.profile(day)
    else:
        archived = archive.read(live, "plan", day)
        rule = archived.get("rule", cfg.profile(day))
        first_run = day == cfg.FIRST_RUN and rule == cfg.RULE_PROFILE
        names = (
            (("groups_v4.json", "groups_sha256"), ("screen_v4.json", "screen_sha256"))
            if first_run
            else (("groups.json", "groups_sha256"), ("screen.json", "screen_sha256"))
        )
        for filename, key in names:
            path = cache / "snapshot" / day / filename
            src.check(
                path.is_file()
                and archive.hash_record(json.loads(path.read_bytes())) == archived[key],
                "收盘同群或风险核验结果缺失、内容已变",
            )
        last = archive.previous(live, cal)
        receipt = morning_receipt(live, day, last)
        result = close_plan(
            cal, inputs, last, receipt, cache, live=live, first_run=first_run
        )
        src.check(
            archived["previous_sha256"] == last["sha256"]
            and archived["previous"] == last["date"]
            and all(
                archive.hash_record(archived[k]) == archive.hash_record(v)
                for k, v in result.items()
                # 17 日首跑档案封存时尚未包含分层股票字段；旧档不补写、不重算摘要。
                if k not in (
                    "funnel_last", "funnel_stocks", "funnel_ranking", "funnel_momentum",
                    "top_code", "top_name", "top_score", "momentum_pass",
                ) or k in archived
            ),
            "离线重算与原档案不一致",
        )
    return dict(kind="replay", date=day, rule=rule, mode="replay", **result)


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
    """同日重试只核验和重发原档案。没有晨核的日期不能按日线补记早盘委托。"""
    clock = now or (lambda: datetime.now(src.SH))
    window(kind, day, clock())
    first_run = kind == "plan" and day == cfg.FIRST_RUN
    path = archive.first_run_path(live) if first_run else archive.address(live, kind, day)
    cache.mkdir(exist_ok=True, parents=True)
    with FileLock(str(cache / "operations.lock"), timeout=5):
        if path.exists():
            archive.inspect_chain(live)
            data = archive.read(live, kind, day)
            if kind == "morning":
                preopen.verify(cache, data)
            if kind == "morning" and archive.executable(data):
                src.check(
                    clock().strftime("%H%M%S") < cfg.MORNING_STOP,
                    "已过新指令截止时间，历史凭据仅可审计",
                )
        else:
            if first_run:
                # 一次性首跑：只读 v3 已封存的 17 日原始快照和 v3 原晨核，
                # 不重新联网取数，不覆盖 v3 原件，不重复结算。
                archive.inspect_chain(live)
                cal, inputs = snapshot.reopen(cache, day)
                last = archive.previous(live, cal)
                receipt = morning_receipt(live, day, last)
                result = close_plan(
                    cal,
                    inputs,
                    last,
                    receipt,
                    cache,
                    live=live,
                    save=not preview,
                    first_run=True,
                )
            else:
                pro = pro if pro is not None else src.client()
                cal = src.calendar(pro, day)
                if cal is None:
                    return dict(kind="closed", date=day, rule=cfg.RULE_PROFILE)
                archive.inspect_chain(live)
                last = archive.previous(live, cal)
                if kind == "morning":
                    src.check(
                        not archive.address(live, "plan", day).exists(),
                        "收盘档案已存在，不能补晨核",
                    )
                    result = morning_check(pro, cal, last, cache, save=not preview)
                else:
                    receipt = morning_receipt(live, day, last)
                    inputs = snapshot.collect(pro, cal, cache, previous=last)
                    result = close_plan(
                        cal, inputs, last, receipt, cache, live=live, save=not preview
                    )
            completed = clock()
            window(kind, day, completed)
            if kind == "morning" and archive.executable(result):
                src.check(
                    completed.strftime("%H%M%S") < cfg.MORNING_STOP,
                    "距竞价结束不足两分钟，取消新买并人工核对原待卖",
                )
            data = {**header(kind, cal, last, completed), **result}
            if kind == "morning":
                checks.receipt(last, data)
                if not preview:
                    preopen.verify(cache, data)
                    # 原材料重算也计入可执行窗口。落盘前再验一次，超时不得补发。
                    checked = clock()
                    window(kind, day, checked)
                    if archive.executable(data):
                        src.check(
                            publish is not None,
                            "可执行晨核必须完成写表回读，不能跳过飞书",
                        )
                        src.check(
                            checked.strftime("%H%M%S") < cfg.MORNING_STOP,
                            "盘前原材料核验完成时已过截止，禁止迟发",
                        )
            else:
                checks.state(data)
            if not preview:
                data = archive.commit(live, data)
        if preview:
            return {**data, "mode": "preview"}
        if kind == "morning" and archive.executable(data):
            src.check(publish is not None, "可执行晨核必须完成写表回读，不能跳过飞书")
        if publish is not None:
            window(kind, day, clock())
            if kind == "morning" and archive.executable(data):
                src.check(
                    clock().strftime("%H%M%S") < cfg.MORNING_STOP,
                    "已过新指令截止时间，本地晨核只供复核，请核对有无实际委托",
                )
            publish(data)
            if kind == "morning" and archive.executable(data):
                returned = clock()
                window(kind, day, returned)
                src.check(
                    returned.strftime("%H%M%S") < cfg.MORNING_STOP,
                    "晨核已封存，写表返回已过新指令截止，禁止迟发，人工核对是否已经委托",
                )
                archive.confirm_dispatch(live, data, returned, clock=clock)
        return data


def sync(kind, day, publish, *, live=src.LIVE, cache=src.CACHE):
    """仅补表，不补发交易提示。必须已有本版本校验通过的正式档案。"""
    src.date(day)
    src.check(
        day >= cfg.EFFECTIVE or (day == cfg.FIRST_RUN and archive.first_run_active(live)),
        "历史版本仅可审计，不允许补表",
    )
    src.check(day <= datetime.now(src.SH).strftime("%Y%m%d"), "禁止同步未来日期")
    with FileLock(str(cache / "operations.lock"), timeout=5):
        archive.inspect_chain(live)
        data = archive.read(live, kind, day)
        if kind == "morning":
            preopen.verify(cache, data)
        else:
            replay(day, live, cache)
        publish(data)
    return dict(
        action="sync",
        date=day,
        kind=kind,
        sha256=data["sha256"],
        mode="audit",
        note="仅同步既有档案，未重新生成计划或授权交易",
    )


def audit(*, live=src.LIVE, cache=src.CACHE):
    """全量离线核账。从原件跨版本连续核对档案和原始输入，不接触行情接口、飞书或研究目录。"""
    initial = archive.inspect_chain(live)
    rows = []
    last = archive.handoff(live)
    timely = 0
    unconfirmed = []
    latest = last["date"]
    for path in archive.files(live, "morning"):
        record = archive.read(live, "morning", path.stem[-8:])
        preopen.verify(cache, record)
        if archive.executable(record):
            if archive.dispatch(live, record["date"], record) is None:
                unconfirmed.append(record["date"])
            else:
                timely += 1
        latest = max(latest, record["date"])
    for path in archive.files(live, "plan"):
        day = path.stem[-8:]
        current = replay(day, live, cache)
        src.check(current["date"] == day, "复算日期错位")
        rows.append(scorecard.movement(last, current))
        last = current
        latest = max(latest, day)
    src.check(
        initial == archive.inspect_chain(live)
        and len(rows) == initial["verified_plans"]
        and timely == initial["confirmed_dispatches"],
        "核对期间新增了档案，稍后再试",
    )
    account = last.get("account", portfolio.empty())
    portfolio.validate(account)
    return dict(
        action="audit",
        rule=cfg.RULE_PROFILE,
        fingerprint=cfg.FINGERPRINT,
        offline=True,
        replayed=len(rows),
        last_record=latest,
        pending_morning=latest if latest > last["date"] else None,
        # 完整交接链包含 v3 最后一个空仓日；v4 首次运行后由 v4 17 日档案接续。
        performance=scorecard.report(rows, account),
        active_performance=scorecard.current(rows, first_run=archive.first_run_active(live)),
        missing_dispatches=unconfirmed,
        model_nav=account["nav"],
        closed=account["closed"],
        won=account["won"],
        held=[p["code"] for p in account["positions"]],
        **initial,
    )
