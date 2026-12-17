"""按交易日封存记录和来源指纹。只允许唯一一份 v1 空仓计划作为起点。"""

from __future__ import annotations
import json
import hashlib
from datetime import datetime
from config import a21337 as cfg
from .provider import check, date, store, SH
from . import checks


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


def address(live, kind, day):
    date(day)
    check(kind in {"morning", "plan"} and day >= cfg.EFFECTIVE, "档案类型或日期越界")
    return live / cfg.VERSION / f"{kind}_{day}.json"


def handoff(live):
    path = live / f"plan_{cfg.PREVIOUS_DAY}.json"
    check(path.is_file(), "缺少指定的 v1 空仓交接档案")
    data = path.read_bytes().replace(b"\r\n", b"\n")
    check(hashlib.sha256(data).hexdigest() == cfg.HANDOFF_SHA, "交接原件校验失败")
    old = json.loads(data)
    check(
        old["date"] == old["signal_day"] == cfg.PREVIOUS_DAY
        and old["rule"] == "a21337_v1"
        and old["algo"] == cfg.ALGO
        and old["has_buy"] is False
        and not old["code"]
        and not old.get("position")
        and not old.get("has_sell"),
        "交接不是已确认空仓",
    )
    return dict(
        date=cfg.PREVIOUS_DAY,
        next_day=cfg.EFFECTIVE,
        position=None,
        code="",
        has_buy=False,
        has_sell=False,
        sha256=cfg.HANDOFF_SHA,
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
        and data["fingerprint"] == record["fingerprint"] == cfg.FINGERPRINT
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
        fingerprint=cfg.FINGERPRINT,
    )
    checksum = hash_record(data)
    # 写入和重新读取本身可能跨过截止时刻。未确认的临时文件不能在日终使用。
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
        # 只撤回本次未完成的确认。保留现场，不删除证据，也不覆盖以前的成功凭据。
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


def read(live, kind, day):
    path = address(live, kind, day)
    check(path.is_file(), "缺少 " + path.name + "，暂停新增，先核对持仓和档案")
    data = json.loads(path.read_bytes())
    checksum = data.pop("sha256", None)
    check(
        checksum == hash_record(data)
        and data["kind"] == kind
        and data["date"] == day
        and data["rule"] == cfg.RULE_PROFILE
        and data["fingerprint"] == cfg.FINGERPRINT
        and data["algo"] == cfg.ALGO
        and data["mode"] == "model",
        path.name + " 日期、策略或内容校验失败",
    )
    created(data)
    if kind == "plan":
        checks.state(data)
    return {**data, "sha256": checksum}


def inspect_chain(live):
    """从交接原件开始验证所有日切及其晨核。允许最后一天仅完成晨核。"""
    prior = handoff(live)
    folder = live / cfg.VERSION
    days = sorted(
        {
            path.stem[-8:]
            for pattern in (
                "plan_????????.json",
                "morning_????????.json",
                "dispatch_????????.json",
            )
            for path in folder.glob(pattern)
        }
    )
    plans = mornings = confirmed = 0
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
        confirmed += int(proof is not None)
        if address(live, "plan", day).exists():
            data = read(live, "plan", day)
            check(
                data["previous_sha256"] == prior["sha256"]
                and data["previous"] == prior["date"]
                and data["morning_sha256"] == (receipt["sha256"] if receipt else None)
                and data["dispatch_sha256"] == proof,
                "日切前序或晨核摘要不符 " + day,
            )
            checks.state(data)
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
    check(day >= cfg.EFFECTIVE and prior < day, "交接日期不匹配")
    if day == cfg.EFFECTIVE:
        check(prior == cfg.PREVIOUS_DAY, "首个收盘日必须承接唯一 v1 空仓")
        last = handoff(live)
    else:
        last = read(live, "plan", prior)
    check(last["next_day"] == day, "前次计划目标交易日不符，不允许重发")
    return last


def commit(live, record):
    """调用方持有跨进程锁。杜绝同日重算覆盖此前发布的版本。"""
    path = address(live, record["kind"], record["date"])
    check(not path.exists(), "拒绝覆盖已锁定计划")
    created(record)
    store(path, {**record, "sha256": hash_record(record)})
    return read(live, record["kind"], record["date"])
