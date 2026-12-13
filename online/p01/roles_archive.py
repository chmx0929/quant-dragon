"""收盘计划的归档与取证。以 daily 的指针为提交标记，禁止从目录兜底猜测。"""

from __future__ import annotations

from datetime import datetime
import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile

from config import roles_online as rule
from .roles_data import DATA, ROOT
from .roles_refresh import SH
from .exit_v7 import _atomic_json, save_exit_result

LIVE = DATA / "live"


def encoded(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def archive_book(book, path, *, bootstrap=False, full=False):
    """留存本日和仍在候选窗的历史成员；full 时保存全部历史情节。"""
    p = book.p
    first = len(p.days) - 1 - rule.MAX_AGE
    recent = [
        book.freeze(w)
        for w in book.waves
        if full or w.confirmed >= first
    ]
    raw = dict(
        date=p.days[-1],
        bootstrap=bootstrap,
        profile=rule.RULE_PROFILE,
        sha256=rule.params_snapshot()["sha256"],
        waves=recent,
        full=bool(full),
        total=len(book.waves),
    )
    data = gzip.compress(encoded(raw), mtime=0)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fh:
        tmp = Path(fh.name)
        fh.write(data)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return dict(
        sha256=hashlib.sha256(data).hexdigest(),
        waves=len(recent),
        total=len(book.waves),
        date=p.days[-1],
        confirmed_today=sum(w["confirmed"] == p.days[-1] for w in recent),
    )


def read_json(path):
    return json.loads(path.read_text(encoding="utf8"))


def verify(payload, day):
    """结构和指纹双校验。买入只能绑定当晚首选的冻结角色，即使其没有同行。"""
    ctx = payload["context"]
    stamp = datetime.fromisoformat(payload["generated_at"])
    if stamp.tzinfo:
        stamp = stamp.astimezone(SH)
    if (
        payload["system"] != "v7"
        or payload["date"] != day
        or payload["run_date"] != day
        or not rule.active(day)
        or stamp.strftime("%Y%m%d") != day
        or stamp.strftime("%H:%M:%S") < rule.CUTOFF
        or payload["rule_profile"] != rule.RULE_PROFILE
        or ctx.get("historical_replay") is not False
        or digest(payload["params"]) != digest(rule.params_snapshot())
        or ctx["role_book"]["date"] != day
        or not ctx["data_dates"]["aligned"]
        or ctx["exit_decision"]["date"] != day
    ):
        raise ValueError("日期、版本或数据未对齐，拒绝发出开盘提示")
    plan = ctx["entry_plan"]
    code = plan["buy_code"]
    if (
        plan["mode"] not in ("buy", "flat", "full", "kill_switch", "unverified")
        or not plan["no_rotation"]
    ):
        raise ValueError("角色计划不允许同开盘换仓")
    if (
        bool(code) != (plan["mode"] == "buy")
        or ctx.get("next_day", "") <= day
        or ctx.get("previous", "") >= day
        or not ctx.get("previous")
        or payload.get("reference") != rule.REFERENCE
        or payload.get("rule_effective_date") != rule.RULE_EFFECTIVE_DATE
        or any(
            ctx["data_dates"].get(k) != day
            for k in ("target", "daily", "etf", "concept", "index")
        )
        or not ctx.get("account_sha256")
        or ctx.get("cutoff") != rule.CUTOFF
    ):
        raise ValueError("信号日、版本或下单状态不匹配")
    pos = ctx["exit_decision"]["positions"]
    if (
        sorted(plan["sell_codes"])
        != sorted(p["code"] for p in pos if p["action"] == "sell")
        or sorted(plan["hold_codes"])
        != sorted(p["code"] for p in pos if p["action"] != "sell")
        or len(pos) > 1
    ):
        raise ValueError("卖出计划与登记仓位不符")
    if code:
        first = payload["candidates"][0]
        if (
            first["code"] != code
            or "peer_lock" not in first
            or first["peer"]["weak"]
            or ctx["exit_decision"]["status"] != "empty"
            or ctx["exit_decision"]["positions"]
            or ctx["reconcile_status"] not in ("empty", "consistent")
            or ctx["kill_switch"]["block_new"]
            or ctx["kill_switch"]["level"] not in ("ok", "L0", "L2")
            or plan["mode"] != "buy"
            or not payload["market_pass"]
            or payload.get("tail30_missing")
        ):
            raise ValueError("买入与仓位、对账或候选不一致")
        lock = first["peer_lock"]
        if lock is not None and (
            lock["confirmed"] >= day or code not in lock["members"]
        ):
            raise ValueError("锁定行情非法")
    return payload


def snapshot(day, root=ROOT):
    directory = root / "data/live"
    doc = read_json(directory / f"daily_{day}.json")
    path = (root / doc["pick_file"]).resolve()
    if (
        doc["run_date"] != day
        or doc["as_of"] != day
        or path.parent != (directory / "v7").resolve()
        or not path.name.startswith("pick_" + day + "_")
        or path.suffix != ".json"
    ):
        raise ValueError("缺少当期正式收盘归档")
    payload = read_json(path)
    if (
        doc["snapshot_sha256"] != digest(payload)
        or doc["context"] != payload["context"]
        or doc["params"] != payload["params"]
        or doc["rule_profile"] != rule.RULE_PROFILE
    ):
        raise ValueError("信号、计划和归档校验和不符")
    role_book = payload["context"]["role_book"]
    book_path = directory / "v7/roles" / f"book_{day}.json.gz"
    if (
        role_book["file"] != book_path.relative_to(root).as_posix()
        or hashlib.sha256(book_path.read_bytes()).hexdigest() != role_book["sha256"]
    ):
        raise ValueError("正式角色底库校验未通过")
    return verify(payload, day)


def lock_for(signal_day, code, root=ROOT):
    original = snapshot(signal_day, root)
    if original["context"]["entry_plan"].get("buy_code") != code:
        raise ValueError("实际买入与信号档案不同，需人工对账，禁止猜测同群")
    return original["candidates"][0]["peer_lock"]


def commit(root, rec, funnel, ctx, book, now):
    """先写各文件，最后原子提交日指针。无 daily 或不完整的角色档案不能用于晨报。"""
    day = rec["date"]
    live, reports = root / "data/live", root / "reports"
    daily = live / f"daily_{day}.json"
    if daily.exists():
        raise ValueError("当晚已归档，不能覆盖已发计划")
    name = f"pick_{day}_{now:%H%M%S%f}.json"
    path = live / "v7" / name
    fp = reports / f"v7_funnel_{day}.json"
    bpath = live / "v7" / "roles" / f"book_{day}.json.gz"
    ctx["role_book"] = dict(
        archive_book(book, bpath), file=bpath.relative_to(root).as_posix()
    )
    hpath = live / "v7" / "roles" / f"book_history_{day}.json.gz"
    ctx["role_history"] = dict(
        archive_book(book, hpath, full=True),
        file=hpath.relative_to(root).as_posix(),
    )
    payload = dict(
        rec,
        system="v7",
        version=rule.RULE_PROFILE,
        run_date=day,
        params=rule.params_snapshot(),
        generated_at=now.isoformat(timespec="seconds"),
        context=ctx,
        funnel_file=fp.relative_to(root).as_posix(),
        funnel_mode=funnel["mode"],
        funnel_universe=funnel["universe"],
        funnel_stages=len(funnel["stages"]),
        funnel_survivors=len(funnel["survivors"]),
        funnel_sha256=digest(funnel),
    )
    verify(payload, day)
    signed = digest(payload)
    _atomic_json(path, payload)
    _atomic_json(fp, funnel)
    _atomic_json(reports / "pick_v7.json", payload)
    if ctx["exit_decision"]["status"] in ("ok", "empty"):
        save_exit_result(
            ctx["exit_decision"],
            archive_dir=reports / "exit_v7_history",
            latest=reports / "exit_v7.json",
        )
    paper = live / "paper_v7.json"
    rows = read_json(paper) if paper.exists() else {"records": []}
    entry = {
        k: rec[k]
        for k in (
            "date",
            "market",
            "rule_profile",
            "rule_effective_date",
            "candidates",
            "all_candidates",
            "n_candidates",
        )
    }
    count = int(bool(ctx["entry_plan"].get("buy_code")))
    entry.update(
        system="v7",
        run_date=day,
        entry_plan=ctx["entry_plan"],
        n_recommend=count,
        recorded_at=payload["generated_at"],
        data_dates=ctx["data_dates"],
    )
    rows["records"] = [x for x in rows["records"] if x["date"] != day] + [entry]
    _atomic_json(paper, rows)
    meta = {
        k: payload[k]
        for k in (
            "system",
            "run_date",
            "rule_profile",
            "funnel_file",
            "funnel_mode",
            "funnel_universe",
            "funnel_stages",
            "funnel_survivors",
            "n_candidates",
            "market",
            "params",
            "context",
        )
    }
    meta.update(
        as_of=day,
        pick_file=path.relative_to(root).as_posix(),
        snapshot_sha256=signed,
        n_recommend=count,
        n_pickable=rec["n_candidates"],
    )
    _atomic_json(daily, meta)
    return snapshot(day, root)
