"""上线前本地核验。只读本机数据与飞书备份，不取令牌，不联系外部服务。"""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import re
import sys

from config import roles_online as rule, v7
from . import roles_run, roles_sheet
from .roles_account import account
from .roles_archive import digest, read_json
from .roles_data import ROOT
from .roles_refresh import SH

BASE_DAY = "20261211"
# 逐字验收本次发布的两段正文，摘要按代码框内单行的 UTF-8 字节计算。
TASK_SHA256 = (
    "202d284417493366c2adcb2536eb9507a72bc1e7f2669c1152ef06d7945a09dd",
    "521e556b2e288da2bebe20b817fceabc6fdf7346717b903f8f4e7fa75bf52596",
)


def validate_schedule(text: str):
    bodies = re.findall(r"```text\r?\n([^\r\n]+)\r?\n```", text)
    expected = (("工作日 09:00", "push"), ("工作日 20:00", "run"))
    if len(bodies) != 2 or len(v7.SCHEDULE) != 2:
        raise ValueError("必须恰好有两段调度正文与两项配置")
    for body, row, (when, cmd) in zip(bodies, v7.SCHEDULE, expected, strict=True):
        call = f"scripts/quant_v7.py {cmd} --harness"
        hour = 9 if cmd == "push" else 20
        if (
            row["time"] != when
            or row["rrule"]
            != f"FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR={hour};BYMINUTE=0"
            or row["cmd"] != call
            or body.count("python.exe") != 1
            or f"E:/anaconda3/python.exe -X utf8 {call}" not in body
            or "E:/quant-dragon" not in body
            or rule.RULE_PROFILE not in body
            or "2026-12-14" not in body
            or "9.5%" in body
        ):
            raise ValueError(f"{when} 配置与交接正文不一致")
    if "首晨只发切换提示" not in bodies[0] or "禁止重发" not in bodies[0]:
        raise ValueError("缺少旧计划失效说明")
    fingerprints = [hashlib.sha256(t.encode("utf-8")).hexdigest() for t in bodies]
    if tuple(fingerprints) != TASK_SHA256:
        raise ValueError("任务正文与本次已验收版本不同，请核对两段完整内容")
    return fingerprints


def inspect():
    active = v7.online_snapshot()
    if (
        active["sha256"] != "5fd30d26240fba23"
        or active["profile"] != "p01_peer_12_4_19"
        or active["effective_date"] != "20261214"
        or active["reference"] != "cond-peer-12-4-19-1"
    ):
        raise ValueError("部署档案与验收版本不符")
    text = (ROOT / "docs/P01_ROLES_HARNESS.md").read_text(encoding="utf8")
    prompts = validate_schedule(text)
    first, body = roles_run.morning(
        dict(day=rule.RULE_EFFECTIVE_DATE, previous=BASE_DAY)
    )
    if (
        first is not None
        or body != roles_run.TRANSITION + roles_run.RISK
        or "唯一拟买" in body
    ):
        raise ValueError("首晨出现非切换正文")
    recon, _ = account(ROOT, datetime.now(SH).strftime("%Y%m%d"))
    boot = read_json(ROOT / "data/live/v7/roles" / f"bootstrap_{BASE_DAY}.json")
    actual = roles_run.check(BASE_DAY, False, False)
    for k in (
        "profile",
        "as_of",
        "sha256",
        "sessions",
        "waves",
        "prices",
        "n_candidates",
        "funnel",
        "etf_as_of",
        "members_as_of",
    ):
        if actual[k] != boot[k]:
            raise ValueError(f"底库与独立重建差异 {k}")
    if (
        actual["waves"] != 5954
        or actual["prices"] != 5579
        or not actual["funnel"]["ok"]
    ):
        raise ValueError("切换前固定日期行情或角色库不符")
    checked = len(roles_sheet.validated_orders())
    status = "未见备份，请先在线预览"
    if roles_sheet.BACKUP.exists():
        saved = read_json(roles_sheet.BACKUP)
        if saved["sha256"] != digest(saved["tabs"]):
            raise ValueError("工作簿本地备份内容发生变化")
        forms = roles_sheet.initial_tables(saved["tabs"])
        if (
            len(forms) != 7
            or any(
                r and r[0] == rule.RULE_EFFECTIVE_DATE
                for r in forms[roles_sheet.SIGNALS]
            )
            or sum(bool(r) and r[0] == "角色回放" for r in forms[roles_sheet.TRADES])
            != checked
        ):
            raise ValueError("本地试排的工作表不符合运行约定")
        status = "原 8 页备份与本地迁移试排通过"
    return dict(
        ok=True,
        scope="仅本机，不代表外部任务或飞书已切换",
        profile=active["profile"],
        sha256=active["sha256"],
        planned_effective_date=rule.RULE_EFFECTIVE_DATE,
        replay_orders=checked,
        waves=actual["waves"],
        account_status=recon["status"],
        registered_positions=len(recon["derived"]),
        first_morning=body,
        local_sheet=status,
        task_text_sha256=prompts,
    )


def main():
    try:
        print(json.dumps(inspect(), ensure_ascii=False, indent=2))
    except Exception as exc:
        print(
            "本机验收中止，禁止据此切换。",
            type(exc).__name__,
            str(exc)[:180],
            file=sys.stderr,
        )
        return 6
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
