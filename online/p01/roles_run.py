"""归档的 P01 单仓编排，保留用于历史复核。check 为隔离验收，正式 run / push 从 quant_v7 进入。"""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
from datetime import datetime
import json
import sys

from filelock import FileLock, Timeout

from config import roles_online as rule
from datahub.rate_limit import get_pro
from engine.v7_peer import Book
from . import roles_refresh as refresh
from . import roles_risk
from .exit_v7 import _atomic_json
from .roles_account import context, fingerprint
from .roles_archive import archive_book, commit, snapshot
from .roles_data import ROOT, build_panel
from .roles_market import Market
from .roles_pick import choose
from .roles_refresh import SH

RISK = "仅为量化研究参考，不构成投资建议。"
TRANSITION = (
    "P01 角色单仓切换提示。今天早晨不重发旧买入计划，不按旧候选开新仓。"
    "今晚收盘数据齐全后首次生成新计划，以后在下一交易日开盘核对。"
    "如券商已有成交，请按真实回报登记。"
)


def build(cal, *, inputs=None, fetch_tail=False):
    day = cal["day"]
    rule.params_snapshot()
    preview = ROOT / "data/live/v7/roles" / f"bounds_{day}.pkl"
    from .roles_data import read

    limits = (
        inputs["limits"] if inputs else (read(preview) if preview.exists() else None)
    )
    p = build_panel(day, limits=limits)
    if inputs:
        refresh.check_close(day, inputs, p.master)
        refresh.validate_panel(p, inputs, cal)
    m = Market(p, fetch_tail=fetch_tail)
    refresh.check_market(m, cal)
    book = Book(p)
    rec, funnel, _ = choose(m, book, day)
    return m, book, rec, funnel


def render(payload, *, morning=False):
    ctx = payload["context"]
    plan = ctx["entry_plan"]
    code = plan["buy_code"]
    pos = ctx["exit_decision"]["positions"]
    when = ctx.get("next_day") or "下一交易日"
    title = "晨间核对" if morning else "收盘计划"
    rows = [
        f"P01 角色单仓 · {title} · {payload['date']} → {when}",
        f"收盘数据已核对 · 情绪 {payload['sent_score']} · 涨停 {payload['limit_up_count']} 家 · "
        f"避弱前 {payload['before_peer']} 只，入选 {payload['n_candidates']} 只。",
    ]
    rows.extend(ctx["kill_switch"].get("alerts", []))
    risk = payload.get("risk") or {}
    if risk.get("cut"):
        rows.append(f"选股池风险排除 {risk['cut']} 只（解禁/证监会未结案）。")
    if payload.get("tail30_missing"):
        rows.append("尾盘数据不全，暂停新增，请核对。")
    for x in pos:
        who = f"{x.get('name') or ''} {x['code']}"
        if x["action"] == "sell":
            why = "、".join(x["reasons"])
            rows.append(
                f"{who} 自 {x['exit_signal_date']} 触发卖出（{why}）。"
                f"{when} 开盘尝试卖出余股，停牌、跌停或未完全成交则继续待卖。"
            )
        elif x["action"] == "nodata" or x.get("close") is None:
            rows.append(f"{who} 当日无有效收盘报价，核查停牌和待卖状态。")
        else:
            protect = "，情绪保护生效" if x.get("protected") else ""
            rows.append(f"{who} 持有，未触发卖出{protect}。")
        if x.get("rule_profile") != rule.RULE_PROFILE:
            rows.append("该持仓沿用切换前的退出规则。")
    if code:
        row = payload["candidates"][0]
        label = "同群强优先" if row["peer"]["strong"] else "普通排序"
        rows.extend(
            [
                f"唯一拟买 {row['name']} {code}，{row['type']}，{label}。",
                f"{when} 开盘核对，按信号收盘估算的放弃线为 {row['abort_open_above']:.2f} 元。"
                "以当日官方参考价上浮 3% 向上取整到分重算，开盘价达到或超过放弃线即跳过。",
                "复核主板非 ST、停牌、涨跌停、可用资金与实际仓位。开盘涨停、无有效报价、"
                "未通过核验或未成交均不追买、不递补。买入当日不卖。",
            ]
        )
    elif plan["mode"] == "unverified":
        rows.append("本次未通过核验，禁止新增。")
    elif pos:
        rows.append("收盘有仓，下一开盘不新增、不换仓。")
    elif not payload["market_pass"]:
        rows.append("情绪或涨停家数未过门槛，下一开盘不新增。")
    elif plan["mode"] == "kill_switch":
        rows.append("账户停机，不新增。")
    else:
        rows.append("无合格候选，下一开盘不新增。")
    rows.append("本任务只提示和记账，不向券商下单。" + RISK)
    return "\n".join(rows)


def ensure_current(payload, day, root):
    if payload["context"]["account_sha256"] != fingerprint(root, day):
        raise ValueError("收盘后账户有变化，须核对实际成交，暂停重发计划")
    return payload


def morning(cal, root=ROOT):
    day, prev = cal["day"], cal["previous"]
    if not rule.active(prev):
        if rule.active(day):
            return None, TRANSITION + RISK
        raise ValueError("角色方案尚未生效")
    payload = ensure_current(snapshot(prev, root), day, root)
    if payload["context"]["next_day"] != day:
        raise ValueError("计划与本次交易日不符，请核对日历")
    return payload, render(payload, morning=True)


def publish(cal, prepared, root=ROOT, *, now=None):
    m, book, rec, funnel = prepared
    day = cal["day"]
    if not cal.get("upcoming") or not rule.active(day) or rec["date"] != day:
        raise ValueError("收盘日尚未生效或日历未覆盖下一交易日")
    now = now or datetime.now(SH)
    if now.strftime("%Y%m%d") != day or now.strftime("%H:%M:%S") < rule.CUTOFF:
        raise ValueError("正式计划只允许当晚 20:00 之后提交")
    if (
        m.p.days[-1] != day
        or funnel["date"] != day
        or not funnel["check"]["ok"]
        or cal["previous"] != m.p.days[-2]
        or cal["upcoming"][0] <= day
    ):
        raise ValueError("当晚日历、漏斗或行情交易日未对齐")
    ctx, recon = context(cal, m, book, rec, root=root)
    _atomic_json(root / "reports/v7_reconcile.json", recon)
    return commit(root, rec, funnel, ctx, book, now)


def evening(pro, cal, log):
    day = cal["day"]
    if not rule.active(day):
        raise ValueError("未到角色方案生效收盘")
    if (ROOT / "data/live" / f"daily_{day}.json").exists():
        record = ensure_current(snapshot(day), day, ROOT)
        log("[角色] 正式计划已提交，复用同一份快照")
    else:
        inputs = refresh.ready(
            lambda: refresh.fetch_close(pro, day), "全市场收盘数据", log
        )
        refresh.sync_close(pro, cal, inputs, log)
        refresh.ready(
            lambda: roles_risk.refresh(day, pro), "风险排除数据", log
        )
        prepared = build(cal, inputs=inputs, fetch_tail=True)
        if not prepared[2].get("risk", {}).get("available"):
            raise ValueError("风险排除数据未就绪，暂停新增")
        record = publish(cal, prepared)
    return record, render(record)


def check(day, online, bootstrap):
    """不读取生产仓位，不写交易档案或通知。bootstrap 只发布可审计的行情段底库。"""
    now = datetime.now(SH)
    if day > now.strftime("%Y%m%d") or (
        day == now.strftime("%Y%m%d") and now.strftime("%H:%M:%S") < rule.CUTOFF
    ):
        raise ValueError("只验收已完成收盘且达到截止时刻的行情")
    if online:
        pro = get_pro()
        cal = refresh.session(pro, day)
        if cal is None:
            raise ValueError("该日休市")
        inputs = refresh.fetch_close(pro, day)
        refresh.ready(lambda: roles_risk.refresh(day, pro), "风险排除数据", log=lambda *a, **k: None)
    else:
        from .roles_data import calendar

        days, _ = calendar(day)
        cal = dict(day=day, previous=days[-2], upcoming=[])
        inputs = None
    m, book, rec, funnel = build(cal, inputs=inputs)
    if rec["tail30_missing"]:
        raise ValueError("尾盘数据不全，验收未通过")
    if not rec.get("risk", {}).get("available"):
        raise ValueError("风险排除数据未就绪，验收未通过")
    info = dict(
        mode="只读预检",
        as_of=day,
        profile=rule.RULE_PROFILE,
        sha256=rule.params_snapshot()["sha256"],
        sessions=len(m.p.days),
        waves=len(book.waves),
        n_candidates=rec["n_candidates"],
        prices=m.p.counts[day],
        verified_with_feed=online,
        etf_as_of=rec["industry_etf"]["available"],
        members_as_of=rec["concept_member_observed"],
        funnel=funnel["check"],
        risk=rec.get("risk"),
    )
    if bootstrap:
        if not online or rule.active(day):
            raise ValueError("仅允许联网验收过的切换前底库")
        dest = ROOT / "data/live/v7/roles"
        info["mode"] = "初始化历史角色状态，无交易计划"
        info["book"] = archive_book(book, dest / f"book_{day}.json.gz", bootstrap=True)
        from datahub.pickle_io import write_pickle

        target = dest / f"bounds_{day}.pkl"
        if not target.exists():
            write_pickle(target, inputs["limits"])
        else:
            from .roles_data import read

            if read(target) != inputs["limits"]:
                raise ValueError("历史官方边界与已验收文件不同，拒绝覆盖")
        _atomic_json(dest / f"bootstrap_{day}.json", info)
    return info


def run(args):
    """正式任务统一入口。Harness 仅转交单份文本，不再并行触发独立通知通道。"""
    from . import quant_v7 as q

    now = datetime.now(SH)
    day = now.strftime("%Y%m%d")
    clock = now.strftime("%H:%M:%S")
    am = args.cmd == "push"
    harness = getattr(args, "harness", False)
    notify = not harness and not getattr(args, "no_push", False)
    payload, cal = None, None
    status = 0
    label = "09:00 晨间提醒" if am else "20:00 主选股"
    if (
        (args.date and not am and args.date != day)
        or getattr(args, "allow_stale", False)
        or getattr(args, "no_refresh", False)
    ):
        print(
            "正式角色任务禁止指定旧日、跳过刷新或放宽时点。离线验收用 roles_run check。"
        )
        return 3
    if getattr(args, "types", "B") != "B" or (
        harness and getattr(args, "no_push", False)
    ):
        print("任务参数冲突，停止发布。")
        return 3
    if (am and not "08:30:00" <= clock < "09:25:00") or (
        not am and clock < rule.CUTOFF
    ):
        print("未在晨间核对或收盘任务时段，不执行。")
        return 3
    output = sys.stdout
    try:
        q.LOCK.parent.mkdir(parents=True, exist_ok=True)
        # 供应商、刷新脚本和写表组件的进度不得混入 Harness 转发的唯一正文。
        with FileLock(str(q.LOCK) + ".roles", timeout=0), redirect_stdout(sys.stderr):
            pro = get_pro()
            cal = refresh.session(pro, day)
            if cal is None:
                print("今天非交易日，跳过。", file=output)
                return 0
            if am and args.date and args.date != cal["previous"]:
                raise ValueError("指定的信号日不是上一交易日")
            payload, message = (
                morning(cal)
                if am
                else evening(pro, cal, lambda s: print(s, file=sys.stderr))
            )
            if payload and payload["context"]["entry_plan"]["mode"] == "unverified":
                status = 6
            if harness:
                try:
                    from .roles_sheet import sync

                    sync(payload, label=label, status="WARN" if status else "ok")
                except (Exception, SystemExit) as exc:
                    status = status or 5
                    message += (
                        f"\n飞书表更新未完成（{type(exc).__name__}），请核对运行日志。"
                    )
                    try:
                        from .roles_sheet import log_result

                        log_result(
                            label, "FAIL", f"表格同步未完成（{type(exc).__name__}）"
                        )
                    except (Exception, SystemExit):
                        message += "写表告警未能记录，请查本机日志。"
                if not am and payload is not None:
                    try:
                        from .roles_maintenance import start

                        start(day)
                    except (OSError, ValueError) as exc:
                        status = status or 5
                        message += f"\n本地行情维护未能启动（{type(exc).__name__}），请核对维护记录。"
            if notify:
                from quant.notify import load_config, send_report

                sent = send_report(
                    "【P01 角色单仓】" + label,
                    message,
                    load_config(),
                    day,
                    meta={"system": "v7", "rule_profile": rule.RULE_PROFILE},
                )
                if sent.get("n_failed"):
                    status = status or 5
            q.log_event(
                args.cmd,
                dict(
                    date=payload["date"] if payload else day,
                    run_date=day,
                    exit_code=status,
                    rule_profile=rule.RULE_PROFILE,
                    harness=harness,
                    n_recommend=int(
                        bool(payload and payload["context"]["entry_plan"]["buy_code"])
                    ),
                ),
            )
    except Timeout:
        print("相同账户已有任务在执行或文件被占用，本次不使用旧计划。")
        return 3
    except (Exception, SystemExit) as exc:
        status = 6
        reason = (
            str(exc)[:170]
            if type(exc) in (ValueError, FileNotFoundError, RuntimeError)
            else type(exc).__name__
        )
        if "http" in reason.lower() or "token" in reason.lower():
            reason = type(exc).__name__
        message = (
            f"P01 角色单仓 {day} {label}未通过核验（{reason}）。"
            "暂停新增，不使用旧计划。请人工核对实际持仓和已有待卖单。" + RISK
        )
        q.log_event(
            "roles_failed", dict(date=day, task=label, error=reason, exit_code=status)
        )
        try:
            if harness:
                from .roles_sheet import log_result

                with redirect_stdout(sys.stderr):
                    log_result(label, "FAIL", reason)
            elif notify:
                from quant.notify import load_config, send_report

                send_report(
                    "【P01 角色单仓】运行告警",
                    message,
                    load_config(),
                    day,
                    meta={"system": "v7", "error": True},
                )
        except (Exception, SystemExit):
            message += "\n运行告警写入失败。"
    print(message)
    return status


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["check", "bootstrap"])
    cli.add_argument("--date", required=True, help="已收盘日期 YYYYMMDD")
    cli.add_argument(
        "--feed", action="store_true", help="联网交叉核对同日原价、限价、停牌和因子"
    )
    args = cli.parse_args()
    bootstrap = args.command == "bootstrap"
    print(
        json.dumps(
            check(args.date, args.feed or bootstrap, bootstrap),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
