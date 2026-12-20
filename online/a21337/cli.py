"""A21337 GH45 统一入口。默认只读。run 处理收盘，push 核验盘前委托。"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import sys
from config import a21337_gh45 as cfg


def status():
    return dict(
        system=cfg.ALGO,
        profile=cfg.RULE_PROFILE,
        effective_date=cfg.EFFECTIVE,
        first_run=cfg.FIRST_RUN,
        first_sha256=cfg.FIRST_SHA,
        sha256=cfg.FINGERPRINT,
        status=cfg.STATUS,
        fingerprint=cfg.FINGERPRINT,
        executor="model",
        wallets=list(cfg.SIDES),
        archive=cfg.VERSION,
        commands=[
            "scripts/a21337.py run --harness",
            "scripts/a21337.py push --harness",
        ],
    )


def doctor():
    from . import provider as src, risk
    from .gh45 import chain
    from .gh45.report import WORKBOOK
    from scripts.feishu_projects import token

    src.check(token("a21337") == WORKBOOK, "飞书项目路由异常")
    src.check(
        risk.resource("labels")["catalog"] == cfg.base.CONCEPTS
        and risk.resource("risk")["asof"] == cfg.ORIGIN
        and risk.resource("prior")["asof"] == cfg.ORIGIN,
        "命名表或风险底表日期错误",
    )
    state = chain.inspect(src.LIVE, src.CACHE, latest=True)
    return {
        **status(),
        "handoff": cfg.FIRST_RUN,
        "handoff_sha256": cfg.HANDOFF_SHA,
        "handoff_input_sha256": cfg.HANDOFF_INPUT_SHA,
        "handoff_morning_sha256": cfg.HANDOFF_MORNING_SHA,
        **state.status(),
        "risk_asof": cfg.ORIGIN,
        "max_budget_bp_per_wallet": cfg.MAX_BP,
        "normal_budget_bp": cfg.BUDGET_BP,
        "reduced_budget_bp": cfg.REDUCED_BP,
        "closed_per_wallet_branch": cfg.WINDOW,
        "buy_discount_bp": {
            w: {str(k): t.discount for k, t in rules.items()}
            for w, rules in cfg.TERMS.items()
        },
        "market_observations": len(state.context["rows"]),
        "opportunity_window": len(state.context["memory"]["recent"]),
        "amount_rank_samples": len(state.context["memory"]["amounts"]),
        "leader_min_ma5_pct": cfg.base.MOMENTUM_MIN,
        "early_disclosures": len(risk.resource("prior")["pending"]),
        "branches": list(cfg.base.BRANCHES),
        "receipt_cutoff": cfg.MORNING_STOP,
        "requires_dispatch_for_fills": True,
        "offline": True,
    }


def _old_summary(record):
    from .report import summary

    return summary(record)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "action",
        nargs="?",
        default="status",
        choices=[
            "run",
            "push",
            "replay",
            "schedule",
            "status",
            "doctor",
            "audit",
            "sync",
        ],
    )
    cli.add_argument("--json", action="store_true")
    cli.add_argument("--date", default="")
    cli.add_argument(
        "--harness", action="store_true", help="兼容外部执行器，不创建或更改任务"
    )
    cli.add_argument(
        "--no-feishu",
        action="store_true",
        help="跳过飞书同步。可执行晨核拒绝跳过，其他正式档仍然封存",
    )
    cli.add_argument(
        "--dry-run",
        action="store_true",
        help="时段内预览，可刷新数据缓存，不封存或发布",
    )
    cli.add_argument(
        "--replay", action="store_true", help="兼容 run --replay，只读离线快照"
    )
    cli.add_argument(
        "--kind", choices=["plan", "morning"], help="只用于补表，选择已封存的计划或晨核"
    )
    opt = cli.parse_args(argv)
    if opt.action == "sync":
        if (
            not opt.kind
            or not opt.date
            or opt.dry_run
            or opt.no_feishu
            or opt.harness
            or opt.replay
        ):
            cli.error(
                "补表仅支持 sync --date YYYYMMDD --kind plan 或 morning 和可选 --json"
            )
    elif opt.kind:
        cli.error("--kind 只能与 sync 一起使用")
    if opt.replay and opt.action != "run":
        cli.error("--replay 仅可搭配 run；也可以直接使用 replay")
    action = "replay" if opt.replay else opt.action
    if action == "replay" and (
        not opt.date or opt.dry_run or opt.harness or opt.no_feishu
    ):
        cli.error("离线回放只接受 --date YYYYMMDD 和可选 --json")
    if opt.harness and (opt.dry_run or opt.no_feishu or opt.date):
        cli.error("正式 --harness 只允许当日、启用写表且非预览的任务")
    if action in ("status", "schedule", "doctor", "audit") and (
        opt.date or opt.dry_run or opt.harness or opt.no_feishu
    ):
        cli.error("只读配置命令仅支持 --json")
    if action in ("status", "schedule"):
        info = status()
        if opt.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(
                f"A21337 限价版 {cfg.RULE_PROFILE} · {cfg.FIRST_RUN} 首跑 · {cfg.EFFECTIVE} 起常规执行 · 参数指纹 {cfg.FINGERPRINT}"
            )
            print("当前代码入口，外部定时任务由用户维护。无券商下单。")
            print(*info["commands"], sep="\n")
        return 0
    from . import provider as src
    from .gh45 import report, service

    try:
        if action == "doctor":
            result = doctor()
        elif action == "audit":
            result = service.audit()
        elif action == "sync":
            result = service.sync(opt.kind, opt.date, report.publish)
        elif action == "replay":
            result = service.replay(opt.date)
        else:
            day = opt.date or datetime.now(src.SH).strftime("%Y%m%d")

            def invoke():
                return service.execute(
                    "plan" if action == "run" else "morning",
                    day,
                    preview=opt.dry_run,
                    publish=None if opt.no_feishu or opt.dry_run else report.publish,
                )

            if action == "push" and opt.harness and not opt.dry_run:
                from .preopen import wait_for_publication

                result = wait_for_publication(invoke)
            else:
                result = invoke()
        if opt.json or action in ("doctor", "audit", "sync"):
            print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        else:
            prefix = {"preview": "预览", "replay": "离线回放", "model": "模型记录"}.get(
                result.get("mode"), ""
            )
            print(
                cfg.ALGO,
                result.get("rule", cfg.RULE_PROFILE),
                prefix,
                report.summary(result)
                if result.get("rule") == cfg.RULE_PROFILE
                else _old_summary(result),
            )
        return 0
    except Exception as exc:
        # SDK 错误可能含令牌或完整请求地址，不把它原样转给外部执行器。
        detail = str(exc) if isinstance(exc, src.InputError) else type(exc).__name__
        print(
            f"A21337 {action} 失败，暂停新增并核对持仓、待卖与本地档案。{detail}",
            file=sys.stderr,
        )
        return 1
