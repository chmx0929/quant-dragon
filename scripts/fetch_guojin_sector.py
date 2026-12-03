#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""国金板块取数 CLI —— 把「板块诊断/核心个股/异动/排行」这条路走成可复现的三步。

## 为什么要有这个脚本

MCP 只能由 Agent 会话调用，Python 进程调不到。项目已有 `datahub.adapters.mcp_adapters`
的文件桥（`request` → Agent 调 MCP → 落结果 → `collect`）。本脚本是**板块这条路的 CLI**：
把"登记请求 / 原样落盘 / 归一 + 封存"三件事固定下来，避免每次临时拼脚本、
每次口径不一样。

## 三步

```bash
# ① 登记（Python 侧，不需要 MCP）
python scripts/fetch_guojin_sector.py enqueue --kind core --code HY0024.BK
#     → 打印 RID，并在 logs/mcp_queue/ 留下 pending 请求

# ② Agent 用 MCP 真正调用后，把**网关原始返回**原样存成文件，再回收
python scripts/fetch_guojin_sector.py collect --rid <RID> --raw artifacts/guojin_core.json

# ③ 看现状（最近落盘 + 口径 + 板块快照结构）
python scripts/fetch_guojin_sector.py status
```

## 落盘约定（每一份都带口径，可复核）

```
data/sector/<YYYYMMDD>/
  raw_<kind>_<key>_<HHMM>.json      # 网关原始返回，**原样**，不裁剪（审计用）
  norm_<kind>_<key>_<HHMM>.json     # 归一产物，配 .fingerprint 冻结
```

- `key` 是板块代码（`HY0024`）或排行方向（`市场主线-概念`）。
- 归一产物走 `datahub.freeze.frozen_write_json`，跨日重写会被拒绝并记
  `data/freeze/conflicts.jsonl` —— 这是项目的一贯纪律，不允许"今天重跑顺手改昨天的数"。
- **输入为空不得用样例兜底**：`result` 为空就写空并如实标注，
  不回退到内置名单（10-27 事故的教训）。

## 成功门（fail-closed）

`block_analysis_data` 的文档口径是 22 个字段齐备 + `quote` 非空才算成功。
不齐时本脚本**不写归一产物**，只打印缺失字段并以退出码 3 结束 ——
`PAYLOAD_INCOMPLETE` 与"该板块没有数据"是两件事，不能混。

其余三类（core / ranking / signal）只校验 `code == 0` 且 `result` 为容器；
`result` 为空数组时照实写空（盘中/盘后榜单可能确实没出）。

## 本脚本**不**做的事

不做板块评价、不排序优选、不产出任何"哪个板块值得看"的结论；
归一后的字段只是把国金返回的数值换成统一命名，**不加工、不推导**。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from datahub import freeze  # noqa: E402
from datahub.adapters.mcp_adapters import fulfill, request  # noqa: E402
from quant.sector import guojin_blocks  # noqa: E402

SECTOR_DIR = ROOT / "data" / "sector"

#: `block_analysis_data` 的成功门字段（对齐国金板块诊断的 22 字段契约）
GATE_FIELDS = (
    "intro", "quote", "dayKlineList", "weekKlineList", "monthKlineList",
    "flowList", "financial", "blockReturn", "technical", "valuation",
    "amount", "positiveDriverResearch", "riskResearch",
    "researchBySinolinkWeekly", "researchByTopBrokerageWeekly", "newsList",
    "stockList", "stockListOfGrowthIndex", "stockListOfValueIndex",
    "stockCodeList", "medianTotalMarketValue", "blockHotType",
)

#: 各 kind 的归一字段（只挑下游实际要用的，其余仍可从 raw 取）
_NORM_FIELDS = {
    "core": ("Code", "Name", "Last", "PercentChange"),
    "ranking": ("Code", "Name", "PercentChange", "PercentChange_3d",
                "PercentChange_5d", "PercentChange_10d", "SecHotScore",
                "AmountFactor", "ETFCode", "ETFName", "ETFPercentChange"),
}


def _now() -> datetime:
    """当前时间（统一入口，便于测试注入）。"""
    return datetime.now()


def unwrap(raw: dict) -> tuple[dict, str]:
    """剥掉网关信封，返回 `(body, 错误说明)`。

    兼容两种形态：`{action,statusCode,body:{code,message,result}}` 与裸 `{code,...}`。
    `code != 0` 一律视为业务失败（`-100` 失败 / `1` 参数错 / `-2` 服务错）。
    """
    body = raw.get("body") if isinstance(raw.get("body"), dict) else raw
    code = body.get("code")
    if code is None:
        return {}, "响应中无 code 字段（不是国金网关返回？）"
    if int(code) != 0:
        return {}, f"业务失败 code={code} message={body.get('message')}"
    return body, ""


def _norm_core(result, meta: dict) -> dict:
    """板块核心个股归一：代码/名称/最新价/涨跌幅（公司简介保留在 raw）。"""
    rows = []
    for r in (result or []):
        rows.append({k: r.get(k) for k in _NORM_FIELDS["core"]})
    return {"kind": "core", **meta, "count": len(rows), "rows": rows}


def _norm_ranking(result, meta: dict) -> dict:
    """板块排行归一：3/5/10 日涨跌幅、热榜分数、额能、对应 ETF。"""
    rows = []
    for r in (result or []):
        item = {k: r.get(k) for k in _NORM_FIELDS["ranking"]}
        item["level"] = guojin_blocks.LEVEL_BY_PREFIX.get(
            str(r.get("Code") or "").split(".")[0][:2].upper(), "")
        rows.append(item)
    return {"kind": "ranking", **meta, "count": len(rows), "rows": rows}


def _norm_diagnosis(result: dict, meta: dict) -> dict:
    """板块诊断归一：只提关键读数，其余原样留在 raw（不推导、不换算）。"""
    q = result.get("quote") or {}
    br = result.get("blockReturn") or {}
    am = result.get("amount") or {}
    fe = result.get("financial") or {}
    return {
        "kind": "diagnosis", **meta,
        "name": q.get("Name"),
        "level": result.get("level") or "",
        "block_type": result.get("blockType") or "",
        # ★ 板块热度标签：国金固定三档「市场主线 / 短期热点 / 近日大涨」，
        #   原样搬运；空数组表示当日未给标签，**不得**补默认值。
        "hot_type": list(result.get("blockHotType") or []),
        "quote": {k: q.get(k) for k in (
            "Last", "PercentChange", "Amount", "TurnoverRate", "Time",
            "RiseCount", "FallCount", "LimitUpCount", "LimitDownCount",
            "MainNetInflowAmount", "TotalCount")},
        # ★ 以下为 T-1 口径（国金字段说明逐条标注），不得当成实时读数
        "block_return_t1": {k: br.get(k) for k in (
            "limitUpCnt", "maxConsecutiveLimit", "idqReturnL5d", "ireturnM",
            "upCountW", "downCountW", "ret5dPct2y")},
        "amount_t1": {k: am.get(k) for k in (
            "turnoverPercentile2y", "turnoverRate80Percentile2y",
            "marketValuePercentile2y")},
        "financial_t1": {k: fe.get(k) for k in (
            "netProfitTot", "netProfitGrowthRate", "operRevGrowthRate",
            "netProfitCagr2y")},
        "intro": result.get("intro"),
    }


def _norm_signal(result: dict, meta: dict) -> dict:
    """板块异动归一：级别/父板块/龙头 Top1~3/成分与涨停家数。"""
    ext = result.get("blockQuoteExtend") or {}
    return {
        "kind": "signal", **meta,
        "block_type": result.get("blockType") or "",
        "level": result.get("level") or "",
        "parent_block": result.get("parentBlock") or {},
        "composition_count": ext.get("CompositionCount"),
        "limit_up_count": ext.get("LimitUpCount"),
        "same_block_rank": ext.get("SameBlockRank"),
        "same_block_count": ext.get("SameBlockCount"),
        "top": [{"name": ext.get(f"Top{i}Name"),
                 "pct": ext.get(f"Top{i}PercentChange")} for i in (1, 2, 3)],
    }


def cmd_enqueue(a: argparse.Namespace) -> int:
    """登记一次取数请求，打印 RID（下一步交给 Agent 真正调用 MCP）。"""
    if a.kind == "core":
        params, method = {"code": a.code}, "block_core_stocks"
    elif a.kind == "diagnosis":
        params, method = {"code": a.code, "param_tob": ""}, "block_analysis_data"
    elif a.kind == "signal":
        params, method = {"code": a.code, "param_tob": ""}, "block_signal_report"
    elif a.kind == "ranking":
        if not (a.module and a.types):
            print("ranking 需要 --module 与 --types", file=sys.stderr)
            return 2
        params, method = {"module": a.module, "types": a.types}, "block_ranking"
        if a.date:
            params["date"] = a.date
    else:
        print(f"未知 kind：{a.kind}", file=sys.stderr)
        return 2

    # 板块代码先过白名单（fail-closed）：查不到就先停下，别让 MCP 空跑
    codes = [c.strip() for c in (a.codes or "").split(",") if c.strip()]
    if codes and a.kind != "ranking":
        # ★ 批量：一次登记多个板块（同 kind），逐条校验白名单，任一不过整批不登记。
        #   为什么整批拒绝而不是跳过：跳过会静默少数一个板块，"面板少一行"没人发现。
        bad = [c for c in codes if guojin_blocks.by_code(c) is None]
        if bad:
            print(f"这些板块代码不在快照白名单内：{bad}"
                  f"（{len(guojin_blocks.load_blocks())} 条，vintage "
                  f"{guojin_blocks.snapshot_meta().get('snapshot_vintage', '—')}）",
                  file=sys.stderr)
            return 4
        method = {"core": "block_core_stocks", "diagnosis": "block_analysis_data",
                  "signal": "block_signal_report"}[a.kind]
        for c in codes:
            params = {"code": c}
            if a.kind in ("diagnosis", "signal"):
                params["param_tob"] = ""
            print(request("guojin", method, params, purpose=f"国金板块·{a.kind}"))
        return 0

    if a.code:
        if guojin_blocks.by_code(a.code) is None:
            print(f"板块代码 {a.code} 不在快照白名单内"
                  f"（{len(guojin_blocks.load_blocks())} 条，vintage "
                  f"{guojin_blocks.snapshot_meta().get('snapshot_vintage', '—')}）",
                  file=sys.stderr)
            return 4

    rid = request("guojin", method, params, purpose=f"国金板块·{a.kind}")
    print(rid)
    return 0


def cmd_collect(a: argparse.Namespace) -> int:
    """回收：原样落盘 raw → 校验 → 归一 → 封存（`--raw` 为网关原始返回文件）。"""
    rp = Path(a.raw)
    if not rp.exists():
        print(f"原始返回文件不存在：{rp}", file=sys.stderr)
        return 2
    raw_bytes = rp.read_bytes()
    try:
        raw = json.loads(raw_bytes.decode("utf-8"))
    except json.JSONDecodeError as e:
        print(f"原始返回不是合法 JSON：{e}", file=sys.stderr)
        return 2

    # 先把"Agent 已执行"这件事记进桥队列，避免 pending 长期挂着
    try:
        fulfill(a.rid, raw, error="")
    except Exception as e:  # noqa: BLE001
        print(f"[warn] 桥回填失败（不影响落盘）：{e}", file=sys.stderr)

    body, err = unwrap(raw)
    if err:
        print(f"取数未成功：{err}", file=sys.stderr)
        return 3

    now = _now()
    date = a.date or now.strftime("%Y%m%d")
    kind = a.kind
    key = (a.code.replace(".", "").upper() if a.code
           else f"{a.module}-{a.types}")
    day_dir = SECTOR_DIR / date
    day_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{kind}_{key}_{now:%H%M}"

    raw_path = day_dir / f"raw_{stem}.json"
    raw_path.write_bytes(raw_bytes)          # 原样，不裁剪、不重排

    result = body.get("result")
    meta = {
        "source": "国金证券 MCP",
        "tool": {"core": "block_core_stocks", "diagnosis": "block_analysis_data",
                 "signal": "block_signal_report", "ranking": "block_ranking"}[kind],
        "block_code": a.code or "",
        "block_level": guojin_blocks.LEVEL_BY_PREFIX.get(
            (a.code or "").split(".")[0][:2].upper(), "") if a.code else "",
        "fetched_at": now.isoformat(timespec="seconds"),
        "request_id": a.rid,
        "raw_file": str(raw_path.relative_to(ROOT)),
        "gap_notes": ("T-1 字段按国金字段说明标注；quote 为实时快照。"
                      if kind == "diagnosis" else ""),
    }

    # ---- 成功门 ----
    if kind == "diagnosis":
        if not isinstance(result, dict):
            print("诊断返回 result 不是对象；不写归一产物", file=sys.stderr)
            return 3
        missing = [f for f in GATE_FIELDS if f not in result or result[f] is None]
        if not result.get("quote"):
            missing.append("quote(空)")
        if missing:
            print(f"PAYLOAD_INCOMPLETE 缺 {len(missing)} 项：{', '.join(missing)}",
                  file=sys.stderr)
            print(f"原始返回已落盘：{raw_path}", file=sys.stderr)
            return 3
        norm = _norm_diagnosis(result, meta)
    elif kind == "core":
        norm = _norm_core(result, meta)
    elif kind == "ranking":
        norm = _norm_ranking(result, meta)
    else:
        if not isinstance(result, dict):
            print("异动返回 result 不是对象；不写归一产物", file=sys.stderr)
            return 3
        norm = _norm_signal(result, meta)

    norm_path = day_dir / f"norm_{stem}.json"
    status, info = freeze.frozen_write_json(
        norm_path, norm, label=f"国金板块·{kind}", artifact_date=date)
    print(json.dumps({"normalized": str(norm_path.relative_to(ROOT)),
                      "raw": str(raw_path.relative_to(ROOT)),
                      "count": norm.get("count"), "freeze": status,
                      "sha1": info.get("sha1")}, ensure_ascii=False))
    return 0


def cmd_status(a: argparse.Namespace) -> int:
    """打印板块快照结构与最近落盘产物（不做任何评价）。"""
    out = {"snapshot": guojin_blocks.block_coverage(), "artifacts": []}
    if SECTOR_DIR.exists():
        for p in sorted(SECTOR_DIR.rglob("norm_*.json"))[-10:]:
            out["artifacts"].append(str(p.relative_to(ROOT)))
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    """CLI 入口（`--help` 看用法；三个子命令：enqueue / collect / status）。"""
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="国金板块取数（三步：登记→落盘→归一）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("enqueue", help="登记取数请求")
    e.add_argument("--kind", required=True,
                   choices=("core", "diagnosis", "signal", "ranking"))
    e.add_argument("--code", default="", help="国金板块代码，如 HY0024.BK")
    e.add_argument("--codes", default="",
                   help="批量：逗号分隔的板块代码（core/diagnosis/signal 用），逐条登记")
    e.add_argument("--module", default="", help="ranking 用：市场主线/短期热点/近日大涨")
    e.add_argument("--types", default="", help="ranking 用：概念/行业")
    e.add_argument("--date", default="", help="ranking 用：YYYYMMDD")
    e.set_defaults(func=cmd_enqueue)

    c = sub.add_parser("collect", help="回收并归一（需先由 Agent 调 MCP）")
    c.add_argument("--rid", required=True)
    c.add_argument("--raw", required=True, help="网关原始返回 JSON 文件路径")
    c.add_argument("--kind", required=True,
                   choices=("core", "diagnosis", "signal", "ranking"))
    c.add_argument("--code", default="")
    c.add_argument("--module", default="")
    c.add_argument("--types", default="")
    c.add_argument("--date", default="")
    c.set_defaults(func=cmd_collect)

    s = sub.add_parser("status", help="板块快照结构与最近产物")
    s.set_defaults(func=cmd_status)

    a = ap.parse_args()
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
