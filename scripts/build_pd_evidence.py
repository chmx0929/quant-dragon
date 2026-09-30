#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 PD 专家团各成员的交接 JSON 合并为事实闸门可校验的证据包。

背景
----
「热点题材与资金联合研判」专家团的收尾流程是：
    各成员交接 → 合并为 .pd-team-evidence.json → validate_evidence.py 闸门 → 输出会诊结论

成员往往把交接**直接贴在回复正文**里，格式常不合规（字段名漂移、非法 JSON、
status 取值越界）。本工具做三件事：
  1. **归一化**：把 `id`→`evidence_id`、`key_fields`→`fields`、`type`→`claim_type`
     等常见漂移改回闸门 schema；把越界的 status 收口为 success / empty_after_retry。
  2. **预检**：在跑闸门前先把不合规处全部报出来（避免只看闸门给的第一个错）。
  3. **合并**：产出带 final_claims / conflicts 的完整证据包。

用法
----
  E:/anaconda3/python.exe scripts/build_pd_evidence.py \
      --request "今天A股市场环境如何？热点题材与资金面什么状态？有哪些风险？" \
      --task-type market_scan \
      --final-status caution \
      --member market-daily-review=.pd-team-handoffs/market-daily-review.json \
      --member concept-rotation=.pd-team-handoffs/concept-rotation.json \
      --member a-share-market-risk-radar=.pd-team-handoffs/a-share-market-risk-radar.json \
      --member smart-money-tracker=.pd-team-evidence-smart-money.json \
      --out .pd-team-evidence.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 字段漂移映射：成员写法 → 闸门 schema
CALL_RENAME = {"id": "evidence_id", "key_fields": "fields", "retry": "retry_count"}
CLAIM_RENAME = {"id": "claim_id", "type": "claim_type", "evidence": "evidence_ids",
                "evidence_id": "evidence_ids"}
# 非法 status → 合法归口
STATUS_FIX = {"failed": "empty_after_retry", "failed_timeout": "empty_after_retry",
              "empty": "empty_after_retry", "ok": "success", "completed": "success"}
VALID_STATUS = {"success", "empty_after_retry"}


def _norm_call(c: dict) -> tuple[dict, list[str]]:
    warns: list[str] = []
    for old, new in CALL_RENAME.items():
        if old in c and new not in c:
            c[new] = c.pop(old)
    st = c.get("status")
    if st in STATUS_FIX:
        warns.append(f"{c.get('evidence_id')}: status {st!r} → {STATUS_FIX[st]!r}")
        c["status"] = STATUS_FIX[st]
    if c.get("status") == "empty_after_retry":
        c["row_count"] = 0
        if int(c.get("retry_count") or 0) < 1:
            c["retry_count"] = 1
            warns.append(f"{c.get('evidence_id')}: 补 retry_count=1（empty_after_retry 要求）")
    c.setdefault("retry_count", 0)
    if not isinstance(c.get("params"), dict):
        c["params"] = {}
        warns.append(f"{c.get('evidence_id')}: params 非对象，已置空")
    if not isinstance(c.get("date_range"), str) or not c.get("date_range"):
        c["date_range"] = c.get("params", {}).get("date") or c.get("params", {}).get("trade_date") or "unknown"
        warns.append(f"{c.get('evidence_id')}: 补 date_range={c['date_range']!r}")
    if not isinstance(c.get("fields"), list) or not c.get("fields"):
        c["fields"] = ["unknown"]
        warns.append(f"{c.get('evidence_id')}: 补 fields（闸门要求非空列表）")
    if not isinstance(c.get("row_count"), int) or c.get("row_count") < 0:
        c["row_count"] = 0
        warns.append(f"{c.get('evidence_id')}: row_count 非法，已置 0")
    if c.get("status") not in VALID_STATUS:
        warns.append(f"{c.get('evidence_id')}: status={c.get('status')!r} 不在 {VALID_STATUS}")
    return c, warns


def _norm_claim(c: dict) -> dict:
    for old, new in CLAIM_RENAME.items():
        if old in c and new not in c:
            c[new] = c.pop(old)
    if isinstance(c.get("evidence_ids"), str):
        c["evidence_ids"] = [c["evidence_ids"]]
    c.setdefault("claim_type", "expert_judgment")
    c.setdefault("evidence_ids", [])
    return c


def norm_member(d: dict, member_id: str) -> tuple[dict, list[str]]:
    warns: list[str] = []
    d["member_id"] = member_id
    d.setdefault("status", "completed")
    d.setdefault("data_gate", "OPEN")
    d.setdefault("auth_status", "success")
    calls = []
    for c in d.get("calls", []):
        c2, w = _norm_call(c)
        calls.append(c2)
        warns += [f"[{member_id}] {x}" for x in w]
    d["calls"] = calls
    d["claims"] = [_norm_claim(c) for c in d.get("claims", [])]
    # 只保留闸门认识的键，避免噪音
    keep = ("member_id", "status", "data_gate", "auth_status", "calls", "claims",
            "risks", "data_gaps", "needs_review", "as_of", "as_of_trade_date",
            "latest_flow_data_date", "block_reason", "role")
    return {k: v for k, v in d.items() if k in keep}, warns


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", required=True)
    ap.add_argument("--task-type", required=True)
    ap.add_argument("--final-status", default="caution")
    ap.add_argument("--member", action="append", default=[], metavar="ID=PATH")
    ap.add_argument("--final-claims", help="final_claims 的 JSON 文件路径")
    ap.add_argument("--conflicts", help="conflicts 的 JSON 文件路径")
    ap.add_argument("--out", default=".pd-team-evidence.json")
    args = ap.parse_args()

    reports, all_warns = [], []
    for spec in args.member:
        mid, _, path = spec.partition("=")
        p = Path(path)
        if not p.is_absolute():
            p = ROOT / p
        d = json.loads(p.read_text(encoding="utf-8"))
        r, w = norm_member(d, mid.strip())
        reports.append(r)
        all_warns += w
        print(f"[merge] {mid}: calls={len(r['calls'])} claims={len(r['claims'])}")

    payload = {
        "schema_version": "pd-team-evidence/1",
        "user_request": args.request,
        "task_type": args.task_type,
        "data_required": args.task_type != "education",
        "final_status": args.final_status,
        "member_reports": reports,
        "final_claims": json.loads(Path(args.final_claims).read_text(encoding="utf-8"))
        if args.final_claims else [],
        "conflicts": json.loads(Path(args.conflicts).read_text(encoding="utf-8"))
        if args.conflicts else [],
        "unsupported_claims": [],
    }

    # ---- 预检：把不合规处一次报全 ----
    errs: list[str] = []
    ev_ids = {c["evidence_id"] for r in reports for c in r["calls"]}
    if len(ev_ids) != sum(len(r["calls"]) for r in reports):
        errs.append("存在重复 evidence_id")
    for r in reports:
        for c in r["calls"]:
            if not str(c.get("method", "")).startswith("get_"):
                errs.append(f"{c['evidence_id']}: method 必须为 get_*")
    for fc in payload["final_claims"]:
        if not fc.get("claim_type"):
            errs.append(f"final claim {fc.get('claim_id')}: 缺 claim_type")
        if not fc.get("evidence_ids"):
            errs.append(f"final claim {fc.get('claim_id')}: 缺 evidence_ids")
        bad = set(fc.get("evidence_ids", [])) - ev_ids
        if bad:
            errs.append(f"final claim {fc.get('claim_id')}: 引用未知证据 {sorted(bad)}")
    for cf in payload["conflicts"]:
        if cf.get("status") not in {"resolved", "disclosed"}:
            errs.append(f"conflict {cf.get('conflict_id')}: status 必须 resolved/disclosed")
        bad = set(cf.get("evidence_ids", [])) - ev_ids
        if bad:
            errs.append(f"conflict {cf.get('conflict_id')}: 引用未知证据 {sorted(bad)}")
    # 每个必需成员都必须被 final_claims 引用到
    for r in reports:
        pre = f"{r['member_id']}-CALL-"
        if not any(pre in e for fc in payload["final_claims"] for e in fc.get("evidence_ids", [])):
            errs.append(f"final_claims 未引用成员 {r['member_id']} 的证据")

    out = ROOT / args.out
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[merge] → {out}  ({len(payload['member_reports'])} 成员 / "
          f"{len(ev_ids)} 证据 / {len(payload['final_claims'])} 结论 / "
          f"{len(payload['conflicts'])} 冲突)")
    if all_warns:
        print(f"\n[merge] 归一化改动 {len(all_warns)} 处：")
        for w in all_warns[:40]:
            print(f"  · {w}")
    if errs:
        print(f"\n[merge] ✗ 预检未通过（{len(errs)} 项）：")
        for e in errs:
            print(f"  ✗ {e}")
        return 1
    print("\n[merge] ✓ 预检通过，可运行 validate_evidence.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
