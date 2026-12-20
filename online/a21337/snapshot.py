"""收盘快照只依赖当日及以前的输入。前一版的交接原件和行情保持只读。"""

from __future__ import annotations

import hashlib
import json
from typing import NamedTuple
import pandas as pd

from config import a21337 as cfg, a21337_gh45 as active
from . import anchors, labels, model, prints, risk
from . import provider as src


class Inputs(NamedTuple):
    prices: dict
    master: pd.DataFrame
    limits: pd.DataFrame
    feed: dict
    execution: dict
    checksum: str
    earlier: dict | None = None


def previous_quotes(cache, cal, previous):
    """只接受从交接快照或前一晚正式计划承接的 95 个共同交易日。"""
    prior = cal["previous"]
    src.date(prior)
    day = cal["day"]
    src.check(
        prior == previous["date"] < day == previous["next_day"]
        and (day == cfg.PREVIOUS_DAY) == (prior == cfg.ORIGIN)
        and (day == cfg.EFFECTIVE) == (prior == cfg.PREVIOUS_DAY),
        "前序收盘与交易日历不一致",
    )
    path = cache / "snapshot" / prior / "manifest.json"
    src.check(path.is_file(), "前一交易日的行情清单缺失，禁止重新补取")
    content = path.read_bytes()
    bridge = prior == cfg.ORIGIN
    if bridge:
        src.check(previous.get("sha256") == cfg.ORIGIN_SHA, "交接计划不符")
    if prior == cfg.PREVIOUS_DAY:
        src.check(
            previous.get("rule") == cfg.RULE_PROFILE
            and previous.get("sha256") == cfg.FIRST_RUN_SHA
            and previous.get("previous") == cfg.ORIGIN
            and previous.get("previous_sha256") == cfg.ORIGIN_SHA
            and previous.get("morning_sha256") == cfg.HANDOFF_MORNING_SHA
            and previous.get("input_sha256") == cfg.HANDOFF_INPUT_SHA,
            "v4 首跑衔接凭据不符",
        )
    claimed = cfg.ORIGIN_INPUT_SHA if bridge else previous.get("input_sha256")
    src.check(
        hashlib.sha256(content).hexdigest() == claimed,
        "前一交易日的行情清单与封存摘要不符",
    )
    meta = json.loads(content)
    ordered = sorted(meta["quotes"])
    # GH45 的切换日引用 18 日 v4 的原始清单，21 日起的清单才使用 GH45 标识。
    profile = (
        active.RULE_PROFILE
        if prior >= active.EFFECTIVE and previous.get("rule") == active.RULE_PROFILE
        else cfg.profile(prior)
    )
    src.check(
        meta["day"] == prior
        and (bridge or meta["profile"] == profile)
        and len(ordered) == cfg.HISTORY_DAYS
        and ordered[-1] == prior
        and ordered[1:] == cal["sessions"][-cfg.HISTORY_DAYS : -1],
        "两次收盘的历史行情窗口不连续",
    )
    return {d: meta["quotes"][d] for d in ordered[1:]}


def collect(pro, cal, cache, *, previous):
    day = cal["day"]
    pinned = previous_quotes(cache, cal, previous)
    raw = src.history(pro, cal, cache, pinned=pinned)
    master = src.master(pro, day)
    earlier = anchors.collect(pro, cal, raw, master)
    limits = src.one_day(pro, day, "limit_list_d")
    feed = risk.load_risk(pro, cal, "close", cache)
    proof = prints.collect(pro, day, raw[day])
    folder = cache / "snapshot" / day
    src.store(folder / "calendar.json", cal)
    src.store(folder / "risk.json", feed)
    src.store(folder / "auction.json", proof)
    src.store(folder / "anchors.json", earlier)
    for name, frame in (("master", master), ("limits", limits)):
        src.atomic(
            folder / (name + ".parquet"),
            frame.to_parquet(index=True, compression="zstd"),
        )
    files = (
        "calendar.json",
        "risk.json",
        "auction.json",
        "anchors.json",
        "master.parquet",
        "limits.parquet",
    )
    manifest = dict(
        day=day,
        profile=active.RULE_PROFILE
        if previous.get("rule") == active.RULE_PROFILE
        else cfg.RULE_PROFILE,
        files={k: src.digest(folder / k) for k in files},
        quotes={d: src.digest(cache / "quotes" / (d + ".parquet")) for d in raw},
    )
    src.check(
        all(manifest["quotes"][d] == sha for d, sha in pinned.items()),
        "收盘过程中历史行情发生变化，暂停封存",
    )
    src.store(folder / "manifest.json", manifest)
    return Inputs(
        raw, master, limits, feed, proof, src.digest(folder / "manifest.json"), earlier
    )


def reopen(cache, day, *, profile=None):
    src.date(day)
    folder = cache / "snapshot" / day
    manifest = folder / "manifest.json"
    src.check(manifest.is_file(), "没有完整的该日离线快照")
    original = manifest.read_bytes()
    info = json.loads(original)
    bridge = day == cfg.ORIGIN
    if bridge:
        src.check(
            hashlib.sha256(original).hexdigest() == cfg.ORIGIN_INPUT_SHA,
            "交接行情清单校验失败",
        )
    files = {"calendar.json", "risk.json", "master.parquet", "limits.parquet"}
    if not bridge:
        files.update(["auction.json", "anchors.json"])
    src.check(
        info["day"] == day
        and set(info["files"]) == files
        and all(src.digest(folder / k) == v for k, v in info["files"].items())
        and (bridge or info["profile"] == (profile or cfg.profile(day))),
        "快照日期、版本或输入摘要异常",
    )
    cal = json.loads((folder / "calendar.json").read_bytes())
    sessions = cal["sessions"][-cfg.HISTORY_DAYS :]
    src.check(
        cal["day"] == day
        and sessions == sorted(set(sessions))
        and sessions[-1] == day
        and len(sessions) == cfg.HISTORY_DAYS
        and set(info["quotes"]) == set(sessions),
        "快照行情、日历或校验不一致",
    )
    raw = src.history(None, cal, cache, pinned=info["quotes"], fresh=False)
    feed = json.loads((folder / "risk.json").read_bytes())
    master = pd.read_parquet(folder / "master.parquet")
    if bridge:
        earlier = {}
        proof = dict(day=day, source="bridge", matched=[], warning="")
        feed["manual_reviews"] = []
    else:
        earlier = json.loads((folder / "anchors.json").read_bytes())
        anchors.validate(
            anchors.required(cal, raw, master), earlier, sessions[0], master
        )
        proof = json.loads((folder / "auction.json").read_bytes())
        src.check(
            isinstance(feed.get("manual_reviews"), list), "快照缺少当时的风险核验清单"
        )
        prints.verify(proof, day, raw[day])
    return cal, Inputs(
        raw,
        master,
        pd.read_parquet(folder / "limits.parquet"),
        feed,
        proof,
        hashlib.sha256(original).hexdigest(),
        earlier,
    )


def calculate(cal, inputs, account, *, history=None, historical_gate=False):
    """先选股，后命名。分类主档不参与门槛、同群计算、排序或退出。"""
    day = cal["day"]
    feed = inputs.feed
    src.check(
        (feed["day"], feed["phase"], feed["through"]) == (day, "close", cal["next"]),
        "风险数据日期或执行阶段不一致",
    )
    panel = model.build(
        cal, inputs.prices, inputs.master, inputs.limits, anchors=inputs.earlier
    )
    risks = risk.screen(feed)
    quotes = inputs.prices[day].reindex(panel.codes)
    conflicts = model.price_conflicts(
        panel,
        *(
            quotes[name].to_numpy(float)
            for name in ("pre_close", "low", "high", "down_limit", "up_limit")
        ),
    )
    decision = model.decide(
        panel,
        risks["blocked"],
        account,
        conflicts=conflicts,
        history=history,
        historical_gate=historical_gate,
    )
    groups = labels.describe(panel)
    for order in decision["orders"]:
        order["group"] = groups.get(order["code"], {})
    decision.update(
        input_sha256=inputs.checksum,
        risk_count=len(risks["blocked"]),
        pending_count=len(risks["pending"]),
        auction_source=inputs.execution["source"],
        warning="。".join(
            v for v in (decision.get("warning"), inputs.execution["warning"]) if v
        ),
    )
    return decision, groups, risks
