"""GH45 只追加的本地凭据。旧日单仓路径仅在交接与历史核对时读取。"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path

from config import a21337_gh45 as cfg
from .. import archive as prior
from .. import provider as src
from ..archive import hash_record, executable
from ..provider import check
from . import account


def path(live, kind, day):
    src.date(day)
    check(
        kind in ("plan", "morning", "dispatch")
        and (day >= cfg.EFFECTIVE or (kind == "plan" and day == cfg.FIRST_RUN)),
        "GH45 档案时点或类型越界",
    )
    return Path(live) / cfg.VERSION / f"{kind}_{day}.json"


def files(live):
    folder = Path(live) / cfg.VERSION
    days = set()
    for file in folder.glob("*.json"):
        name, sep, day = file.stem.partition("_")
        check(
            sep and file == path(live, name, day) and file.is_file(),
            "GH45 目录有不明档案",
        )
        days.add(day)
    return sorted(days)


def handoff(live):
    state = prior.inspect_chain(live)
    check(
        state["last_plan"] == cfg.FIRST_RUN
        and state["verified_plans"] == 2
        and state["verified_mornings"] == 2
        and state["confirmed_dispatches"] == 0,
        "v4 交接后存在并行计划、晨核或待核账目",
    )
    previous = prior.read(live, "plan", cfg.FIRST_RUN)
    receipt = prior.read(live, "morning", cfg.FIRST_RUN)
    old = previous["account"]
    check(
        previous["sha256"] == cfg.HANDOFF_SHA
        and previous["input_sha256"] == cfg.HANDOFF_INPUT_SHA
        and previous["morning_sha256"] == receipt["sha256"] == cfg.HANDOFF_MORNING_SHA
        and previous["next_day"] == cfg.EFFECTIVE
        and not previous["orders"]
        and not previous["has_sell"]
        and old["cash"] == old["nav"] == 1
        and not old["positions"]
        and not old["closed"]
        and not executable(receipt),
        "18 日 v4 未清空或交接原件内容不符",
    )
    return previous, receipt


def header(kind, day, last, stamp):
    return dict(
        kind=kind,
        date=day,
        algo=cfg.ALGO,
        rule=cfg.RULE_PROFILE,
        fingerprint=cfg.FINGERPRINT,
        mode="model",
        created_at=stamp.isoformat(timespec="seconds"),
        previous=last["date"],
        previous_sha256=last["sha256"],
    )


def link(current, last):
    check(
        (current["previous"], current["previous_sha256"])
        == (last["date"], last["sha256"])
        and last["next_day"] == current["date"]
        and datetime.fromisoformat(last["created_at"])
        <= datetime.fromisoformat(current["created_at"]),
        "GH45 计划或晨核未连续承接",
    )


def validate(data, kind, day):
    check(
        (
            data["kind"],
            data["date"],
            data["algo"],
            data["rule"],
            data["fingerprint"],
            data["mode"],
        )
        == (kind, day, cfg.ALGO, cfg.RULE_PROFILE, cfg.FINGERPRINT, "model"),
        "GH45 策略、指纹、日期或模式错误",
    )
    if day == cfg.FIRST_RUN:
        stamp = datetime.fromisoformat(data["created_at"])
        check(
            kind == "plan"
            and data["previous"] == day
            and data["previous_sha256"] == cfg.HANDOFF_SHA
            and data["next_day"] == cfg.EFFECTIVE
            and data["morning_sha256"] == cfg.HANDOFF_MORNING_SHA
            and data["dispatch_sha256"] is None
            and data["input_sha256"] == cfg.HANDOFF_INPUT_SHA
            and stamp.utcoffset() == src.SH.utcoffset(stamp)
            and cfg.FIRST_RUN < stamp.strftime("%Y%m%d") < cfg.EFFECTIVE,
            "GH45 首跑时间或交接凭据错误",
        )
    else:
        prior.created(data)
        check(data["previous"] < day, "非首跑计划必须从上一交易日承接")
    if kind == "plan":
        check(
            data["signal_day"] == day and src.date(day) < src.date(data["next_day"]),
            "交易日或计划日错误",
        )
        account.validate_orders(data)
    else:
        check(
            data["signal_day"] == data["previous"]
            and data["approved"]
            == data["has_buy"]
            == any(d["approved"] for d in data["decisions"])
            and data["has_sell"] == bool(data["exits"]),
            "晨核资格或待卖标记不一致",
        )


def read(live, kind, day):
    check(kind in ("plan", "morning"), "只读 GH45 晨核或计划")
    record, sha = prior._load(path(live, kind, day))
    validate(record, kind, day)
    if day == cfg.FIRST_RUN:
        check(sha == cfg.FIRST_SHA, "GH45 首跑摘要与配置不符")
    return {**record, "sha256": sha}


def commit(live, data):
    kind, day = data["kind"], data["date"]
    target = path(live, kind, day)
    check("sha256" not in data and not target.exists(), "GH45 档案已封存，禁止覆盖")
    validate(data, kind, day)
    check(day >= cfg.EFFECTIVE, "首跑已封存，缺件只能从原备份恢复")
    packed = dict(**data, sha256=hash_record(data))
    src.store(target, packed)
    result = read(live, kind, day)
    check(hash_record(result) == hash_record(packed), "GH45 本地档案回读失败")
    return result


def dispatch(live, day, receipt):
    file = path(live, "dispatch", day)
    if not file.exists():
        return None
    proof, sha = prior._load(file)
    check(
        executable(receipt)
        and proof["morning_sha256"] == receipt["sha256"]
        and proof["kind"] == "dispatch"
        and proof["date"] == receipt["date"] == day
        and proof["fingerprint"] == receipt["fingerprint"] == cfg.FINGERPRINT
        and proof["rule"] == cfg.RULE_PROFILE,
        "GH45 发布回读与晨核不匹配",
    )
    check_stamp(receipt, datetime.fromisoformat(proof["confirmed_at"]))
    return sha


def check_stamp(receipt, stamp):
    check(
        stamp.utcoffset() == src.SH.utcoffset(stamp)
        and stamp.strftime("%Y%m%d") == receipt["date"]
        and datetime.fromisoformat(receipt["created_at"]) <= stamp
        and stamp.strftime("%H%M%S") < cfg.MORNING_STOP,
        "09:23 前未完成晨核发布及确认，禁止迟发，人工核对已报委托",
    )


def confirm(live, receipt, returned, clock):
    """飞书写入回读成功后才进入。迟到只留下无效暂存，绝不授权日终成交。"""
    day = receipt["date"]
    check(
        executable(receipt)
        and receipt == read(live, "morning", day)
        and not path(live, "plan", day).exists(),
        "晨核不可追认",
    )
    check_stamp(receipt, returned)

    def timely():
        stamp = clock()
        check_stamp(receipt, stamp)
        check(stamp >= returned, "本地时间倒退")

    if dispatch(live, day, receipt) is not None:
        timely()
        return
    data = dict(
        kind="dispatch",
        date=day,
        rule=cfg.RULE_PROFILE,
        fingerprint=cfg.FINGERPRINT,
        morning_sha256=receipt["sha256"],
        confirmed_at=returned.isoformat(timespec="microseconds"),
    )
    payload = dict(**data, sha256=hash_record(data))
    target = path(live, "dispatch", day)
    pending = target.with_suffix(".pending")
    src.store(pending, payload)
    check(json.loads(pending.read_bytes()) == payload, "本地回读凭据暂存异常")
    timely()
    pending.replace(target)
    try:
        check(dispatch(live, day, receipt) == payload["sha256"], "本地确认回读失败")
        timely()
    except BaseException:
        target.replace(pending)
        raise
