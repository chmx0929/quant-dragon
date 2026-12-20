"""核验截至 12 月 18 日的 v1、v3、v4 交接账，提供共用的摘要与时间校验。

17 日 v4 使用 v3 的原晨核和原始快照，v3 原计划只供审计。
18 日 v4 晨核和计划链接到 GH45 首次计划，之后的地址由 gh45.journal 管理。
"""

from __future__ import annotations
import json
import hashlib
from datetime import datetime
from config import a21337 as cfg
from .provider import check, date, store, SH
from . import checks, sizing, portfolio, scorecard


def hash_record(record):
    return hashlib.sha256(
        json.dumps(
            record,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf8")
    ).hexdigest()


def _version_path(live, version, kind, day):
    return live / version / f"{kind}_{day}.json"


def _v3_path(live, kind, day):
    return _version_path(live, cfg.V3_VERSION, kind, day)


def _v4_path(live, kind, day):
    return _version_path(live, cfg.VERSION, kind, day)


def first_run_path(live):
    return _v4_path(live, "plan", cfg.FIRST_RUN)


def first_run_active(live):
    return first_run_path(live).is_file()


def address(live, kind, day):
    """返回旧链审计地址。17 日只有晨核沿用 v3，v4 首跑文件缺失也绝不切回 v3。"""
    date(day)
    check(kind in {"morning", "plan"} and day >= cfg.PREVIOUS_DAY, "档案类型或日期越界")
    if kind == "plan" and day == cfg.FIRST_RUN:
        return first_run_path(live)
    return _version_path(live, cfg.version(day), kind, day)


def active_plan_path(live, day):
    """在 v4 交接链中，17 日的有效计划为 limit_v4 档案。"""
    return address(live, "plan", day)


def handoff(live):
    path = live / f"plan_{cfg.ORIGIN}.json"
    check(path.is_file(), "缺少指定的 v1 空仓交接档案")
    data = path.read_bytes().replace(b"\r\n", b"\n")
    check(hashlib.sha256(data).hexdigest() == cfg.ORIGIN_SHA, "交接原件校验失败")
    old = json.loads(data)
    check(
        old["date"] == old["signal_day"] == cfg.ORIGIN
        and old["rule"] == "a21337_v1"
        and old["algo"] == cfg.ALGO
        and old["has_buy"] is False
        and not old["code"]
        and not old.get("position")
        and not old.get("has_sell"),
        "交接不是已确认空仓",
    )
    return dict(
        date=cfg.ORIGIN,
        next_day=cfg.PREVIOUS_DAY,
        position=None,
        code="",
        has_buy=False,
        has_sell=False,
        sha256=cfg.ORIGIN_SHA,
        rule=old["rule"],
    )


def executable(record):
    """只有可申报的晨核才需要在截止前获得写入回读凭据。"""
    return bool(
        record and (record["approved"] or any(e["submit"] for e in record["exits"]))
    )


def dispatch_path(live, day):
    return address(live, "morning", day).with_name(f"dispatch_{day}.json")


def dispatch(live, day, record):
    """只核对发布端按时回读的证明，不能据此认定实际收件或委托成功。"""
    path = dispatch_path(live, day)
    if not path.exists():
        return None
    data = json.loads(path.read_bytes())
    checksum = data.pop("sha256", None)
    check(
        executable(record)
        and checksum == hash_record(data)
        and data["morning_sha256"] == record["sha256"]
        and data["date"] == day == record["date"]
        and data["fingerprint"] == record["fingerprint"] == cfg.fingerprint(day)
        and data["kind"] == "dispatch",
        "晨核发布回读凭据与原档不符 " + day,
    )
    stamp = datetime.fromisoformat(data["confirmed_at"])
    check(
        stamp.tzinfo is not None
        and stamp.utcoffset() == SH.utcoffset(stamp)
        and stamp.strftime("%Y%m%d") == day
        and datetime.fromisoformat(record["created_at"]) <= stamp
        and stamp.strftime("%H%M%S") < cfg.MORNING_STOP,
        "晨核发布回读时间越界 " + day,
    )
    return checksum


def confirm_dispatch(live, record, returned, *, clock):
    """仅由正式晨核在飞书回读成功后调用。失败重试保留首次回读时刻，补表不能调用。"""
    day = record["date"]
    check(
        executable(record)
        and record == read(live, "morning", day)
        and not address(live, "plan", day).exists(),
        "拒绝追认非执行性、已变动或已结算的晨核",
    )
    check(
        returned.tzinfo is not None
        and returned.utcoffset() == SH.utcoffset(returned)
        and returned.strftime("%Y%m%d") == day
        and datetime.fromisoformat(record["created_at"]) <= returned
        and returned.strftime("%H%M%S") < cfg.MORNING_STOP,
        "拒绝追认过期晨核",
    )

    def check_ready():
        ready = clock()
        check(
            ready.tzinfo is not None
            and ready.utcoffset() == SH.utcoffset(ready)
            and ready.strftime("%Y%m%d") == day
            and returned <= ready
            and ready.strftime("%H%M%S") < cfg.MORNING_STOP,
            "写表已确认，但本地回执返回时间异常或已过截止，禁止迟发，人工核对是否已经委托",
        )

    if dispatch(live, day, record) is not None:
        # 重新读取迟到不能撤销先前已完成的确认。
        check_ready()
        return
    data = dict(
        kind="dispatch",
        date=day,
        confirmed_at=returned.isoformat(timespec="microseconds"),
        morning_sha256=record["sha256"],
        fingerprint=cfg.fingerprint(day),
    )
    checksum = hash_record(data)
    target = dispatch_path(live, day)
    pending = target.with_suffix(".pending")
    payload = {**data, "sha256": checksum}
    store(pending, payload)
    check(json.loads(pending.read_bytes()) == payload, "发布回读凭据暂存失败")
    check_ready()
    pending.replace(target)
    try:
        check(dispatch(live, day, record) == checksum, "发布回读凭据保存失败")
        check_ready()
    except BaseException:
        if target.exists():
            target.replace(pending)
        raise


def created(record):
    """文件摘要只保证内容未变化，还需核对信号日期、时区和实际生成窗口。"""
    stamp = datetime.fromisoformat(record["created_at"])
    check(
        stamp.tzinfo is not None
        and stamp.utcoffset() == SH.utcoffset(stamp)
        and stamp.strftime("%Y%m%d") == record["date"],
        "档案生成日期或时区有误",
    )
    clock = stamp.strftime("%H%M%S")
    if record["kind"] == "morning":
        check(
            "090000" <= clock < (cfg.MORNING_STOP if executable(record) else "092500"),
            "晨核凭据记载的生成时间越界",
        )
    else:
        check(record["kind"] == "plan" and clock >= "200000", "计划生成时间越界")


def _load(path):
    check(path.is_file(), "缺少 " + path.name + "，暂停新增，先核对持仓和档案")
    data = json.loads(path.read_bytes())
    checksum = data.pop("sha256", None)
    check(checksum == hash_record(data), path.name + " 内容校验失败")
    return data, checksum


def _read_v3_morning(live):
    data, checksum = _load(_v3_path(live, "morning", cfg.FIRST_RUN))
    check(
        checksum == cfg.HANDOFF_MORNING_SHA
        and data["kind"] == "morning"
        and data["date"] == cfg.FIRST_RUN
        and data["rule"] == cfg.V3_PROFILE
        and data["fingerprint"] == cfg.V3_FINGERPRINT
        and data["algo"] == cfg.ALGO
        and data["mode"] == "model",
        "v3 晨核交接原件不符，禁止改写历史、回填或按新规则重算",
    )
    created(data)
    check(
        data["previous"] == cfg.ORIGIN
        and data["previous_sha256"] == cfg.ORIGIN_SHA
        and data["signal_day"] == cfg.ORIGIN
        and data["account"] == portfolio.empty(),
        "v3 晨核交接不是指定空仓",
    )
    return {**data, "sha256": checksum}


def _read_v3_plan(live):
    data, checksum = _load(_v3_path(live, "plan", cfg.FIRST_RUN))
    check(
        checksum == cfg.HANDOFF_SHA
        and data["kind"] == "plan"
        and data["date"] == cfg.FIRST_RUN
        and data["rule"] == cfg.V3_PROFILE
        and data["fingerprint"] == cfg.V3_FINGERPRINT
        and data["algo"] == cfg.ALGO
        and data["mode"] == "model",
        "v3 空仓交接原件不符，禁止改写历史、回填或按新规则重算",
    )
    created(data)
    check(
        data["input_sha256"] == cfg.HANDOFF_INPUT_SHA
        and data["previous"] == cfg.ORIGIN
        and data["previous_sha256"] == cfg.ORIGIN_SHA
        and data["morning_sha256"] == cfg.HANDOFF_MORNING_SHA
        and data["next_day"] == cfg.EFFECTIVE
        and data["account"] == portfolio.empty()
        and not data["orders"]
        and not data["has_buy"]
        and not data["has_sell"],
        "v3 交接不是指定空仓",
    )
    data["sha256"] = checksum
    checks.state(data)
    return data


def _read_v4_first(live):
    data, checksum = _load(first_run_path(live))
    check(checksum == cfg.FIRST_RUN_SHA, "v4 首次运行原件与锁定摘要不符，禁止替换")
    check(
        data["kind"] == "plan"
        and data["date"] == cfg.FIRST_RUN
        and data["rule"] == cfg.RULE_PROFILE
        and data["fingerprint"] == cfg.FINGERPRINT
        and data["algo"] == cfg.ALGO
        and data["mode"] == "model",
        "v4 首次运行档案日期、策略或内容校验失败",
    )
    created(data)
    check(
        data["previous"] == cfg.ORIGIN
        and data["previous_sha256"] == cfg.ORIGIN_SHA
        and data["morning_sha256"] == cfg.HANDOFF_MORNING_SHA
        and data["input_sha256"] == cfg.HANDOFF_INPUT_SHA
        and data["next_day"] == cfg.EFFECTIVE
        and data["account"] == portfolio.empty()
        and data.get("history") == sizing.empty()
        and not data["orders"]
        and not data["has_buy"]
        and not data["has_sell"]
        and not data.get("position"),
        "v4 首次运行只承接 v1 空仓与 v3 原晨核，不得重复结算或引入持仓",
    )
    data["sha256"] = checksum
    checks.state(data)
    return data


def read(live, kind, day):
    if kind == "morning":
        if day == cfg.FIRST_RUN:
            return _read_v3_morning(live)
        path = address(live, kind, day)
        data, checksum = _load(path)
        check(
            data["kind"] == kind
            and data["date"] == day
            and data["rule"] == cfg.profile(day)
            and data["fingerprint"] == cfg.fingerprint(day)
            and data["algo"] == cfg.ALGO
            and data["mode"] == "model",
            path.name + " 日期、策略或内容校验失败",
        )
        created(data)
        return {**data, "sha256": checksum}
    check(kind == "plan", "未知账簿类型")
    if day == cfg.FIRST_RUN:
        return _read_v4_first(live)
    path = address(live, kind, day)
    data, checksum = _load(path)
    check(
        data["kind"] == kind
        and data["date"] == day
        and data["rule"] == cfg.profile(day)
        and data["fingerprint"] == cfg.fingerprint(day)
        and data["algo"] == cfg.ALGO
        and data["mode"] == "model",
        path.name + " 日期、策略或内容校验失败",
    )
    created(data)
    data["sha256"] = checksum
    checks.state(data)
    return data


def files(live, kind):
    """只枚举有效链。错放的晨核、计划和孤立回执必须报错，不能从核账中消失。"""
    check(kind in {"plan", "morning", "dispatch"}, "未知账簿类型")
    result = []
    for version in (cfg.V3_VERSION, cfg.VERSION):
        for path in (live / version).glob(f"{kind}_*.json"):
            day = path.stem[len(kind) + 1 :]
            date(day)
            if version == cfg.V3_VERSION:
                check(
                    day == cfg.FIRST_RUN and kind in {"morning", "plan"},
                    "旧版目录中出现非交接记录 " + path.name,
                )
                if kind == "plan":
                    continue  # _read_v3_plan 单独验原件，绝不计入正式净值。
            check(
                day >= cfg.EFFECTIVE
                or (day == cfg.FIRST_RUN and kind in {"plan", "morning"}),
                "档案日期不属于当前链 " + day,
            )
            expected = (
                dispatch_path(live, day)
                if kind == "dispatch"
                else address(live, kind, day)
            )
            check(path.is_file() and path == expected, "档案版本目录错误 " + day)
            result.append(path)
    return sorted(result, key=lambda path: path.stem[-8:])


def inspect_chain(live):
    """核验 v3 原链与 v4 活跃链；v4 首跑后 v3 原计划只作历史证据，不参与承接。"""
    prior = handoff(live)
    v3_morning = _read_v3_morning(live)
    check(
        v3_morning["previous"] == prior["date"]
        and v3_morning["previous_sha256"] == prior["sha256"],
        "v3 晨核与前序交接不符",
    )
    checks.receipt(prior, v3_morning)
    v3_plan = _read_v3_plan(live)
    check(
        v3_plan["previous"] == prior["date"]
        and v3_plan["previous_sha256"] == prior["sha256"]
        and v3_plan["morning_sha256"] == v3_morning["sha256"],
        "v3 原计划与交接或晨核不符",
    )
    mornings = 1
    first = _read_v4_first(live)
    check(
        first["previous"] == prior["date"]
        and first["previous_sha256"] == prior["sha256"]
        and first["morning_sha256"] == v3_morning["sha256"],
        "v4 首次运行与前序交接或原晨核不符",
    )
    scorecard.movement(prior, first)
    prior = first
    plans = 1
    confirmed = 0
    days = sorted(
        {
            p.stem[-8:]
            for kind in ("morning", "plan", "dispatch")
            for p in files(live, kind)
            if p.stem[-8:] >= cfg.EFFECTIVE
        }
    )
    for day in days:
        check(prior["next_day"] == day, "本地计划不连续 " + day)
        receipt = None
        if address(live, "morning", day).exists():
            receipt = read(live, "morning", day)
            check(
                receipt["previous_sha256"] == prior["sha256"]
                and receipt["signal_day"] == prior["date"]
                and receipt["code"] == prior["code"],
                "晨核与原计划不符 " + day,
            )
            checks.receipt(prior, receipt)
            mornings += 1
        proof = dispatch(live, day, receipt)
        if proof is not None:
            confirmed += 1
        if address(live, "plan", day).exists():
            data = read(live, "plan", day)
            check(
                data["previous_sha256"] == prior["sha256"]
                and data["previous"] == prior["date"]
                and data["morning_sha256"] == (receipt["sha256"] if receipt else None)
                and data["dispatch_sha256"] == proof,
                "日切前序或晨核摘要不符 " + day,
            )
            # 核验现金、平仓数与委托事件，不能只相信后一份档案自行重算的摘要。
            checks.settlement(receipt, data["events"], proof)
            scorecard.movement(prior, data)
            expected = sizing.advance(prior, day, data["events"], data["account"])
            check(data["history"] == expected, "平仓历史与封存事件不连续 " + day)
            prior = data
            plans += 1
    return dict(
        verified_plans=plans,
        verified_mornings=mornings,
        last_plan=prior["date"],
        confirmed_dispatches=confirmed,
    )


def previous(live, cal):
    day = cal["day"]
    prior = cal["previous"]
    check(day >= cfg.PREVIOUS_DAY and prior < day, "交接日期不匹配")
    if day == cfg.PREVIOUS_DAY:
        check(prior == cfg.ORIGIN, "首个收盘日必须承接唯一 v1 空仓")
        last = handoff(live)
    else:
        check(
            (day == cfg.EFFECTIVE) == (prior == cfg.PREVIOUS_DAY),
            "不能跳过 v4 首次运行交接",
        )
        last = read(live, "plan", prior)
    check(last["next_day"] == day, "前次计划目标交易日不符，不允许重发")
    return last


def commit(live, record):
    """调用方持有跨进程锁。杜绝同日重算覆盖此前发布的版本。"""
    from .provider import ROOT

    check(
        live.resolve() != (ROOT / "data/live/a21337").resolve(),
        "旧版正式档案已封存，不接受新增",
    )
    check(record["date"] >= cfg.EFFECTIVE, "历史版本只能只读审计")
    path = address(live, record["kind"], record["date"])
    check(not path.exists(), "拒绝覆盖已锁定计划")
    created(record)
    store(path, {**record, "sha256": hash_record(record)})
    return read(live, record["kind"], record["date"])
