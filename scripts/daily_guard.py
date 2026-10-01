#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 每日任务心跳与失败告警（P1-E，2026-10-01）。

为什么需要
----------
定时任务（automation `e4f5a7e4`，每交易日 09:00）是**无人值守**的。
它最危险的失败模式不是「报错退出」（那至少会留下 traceback），而是：

1. **静默失败** —— 某个上游步骤抓取失败但没报错，下游用旧数据照常出报告。
   本项目实测过：`ladder_20260930.json` 是 0 涨停的坏版本，
   文件存在、能解析、字段齐全，**内容无效**。
2. **漏跑** —— 编排者以为跑了、实际跳过了某步（如忘了跑 `settle`、`smoke`）。
3. **整轮没跑** —— 机器关机 / 自动化被停用，而用户以为一切正常。

所以判据必须是「**步骤是否被显式登记为 ok**」，而不是「文件是否存在」。

用法（供自动化 prompt 逐句调用）
--------------------------------
    # ① 开头：开一轮（返回 run_id，写进 heartbeat）
    E:/anaconda3/python.exe scripts/daily_guard.py --begin

    # ② 每步跑完登记一次（成功/失败/跳过都要记，不许不记）
    E:/anaconda3/python.exe scripts/daily_guard.py --step limit_up --status ok   --detail "101 家涨停"
    E:/anaconda3/python.exe scripts/daily_guard.py --step playbook --status fail --detail "新鲜度门退出码 3"
    E:/anaconda3/python.exe scripts/daily_guard.py --step settle   --status skip --detail "非交易日"

    # ③ 结尾：判定是否需要告警（需要则打印 ALERT 行、写 ALERTS.md）
    E:/anaconda3/python.exe scripts/daily_guard.py --check

`--check` 退出码：**0 = 健康；1 = 需要告警**。

健康判据（任一不满足即告警）
----------------------------
A. 本轮**所有已登记步骤**都不为 `fail`；
B. 本轮**必须包含 `REQUIRED_STEPS` 的全部步骤**（漏跑即告警 —— 静默跳过最危险）；
C. 距离上一次健康运行不超过 `--max-silence-hours`（默认 80h，覆盖周末 72h + 余量）。

产出
----
- `data/live/heartbeat.jsonl`  每步一行，append-only，历史全留；
- `data/live/heartbeat.json`   最近一次运行的汇总快照（人/机快速读）；
- `data/live/ALERTS.md`        需要告警时的醒目清单（人可读）。

★ 关于邮件告警：本机 Agent 邮箱当前**未开通**，故本脚本**只**产出告警清单与
   机器可读的 `ALERT:` 行；把 `ALERT:` 行转成邮件由编排层（自动化 prompt）决定。
   若日后开通邮箱，直接在 prompt 里把 `ALERT:` 行发出即可，本脚本无需改动。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402

# ★ 可用环境变量 QD_LIVE_DIR 覆盖落盘目录 —— 只为让 selftest 能在临时目录里
#   验证「失败/漏跑」分支而不污染真实心跳（真实心跳是 append-only 的）。
LIVE_DIR = Path(os.environ["QD_LIVE_DIR"]) if os.environ.get("QD_LIVE_DIR") \
    else DATA_DIR / "live"
JSONL = LIVE_DIR / "heartbeat.jsonl"
SNAP = LIVE_DIR / "heartbeat.json"
ALERTS = LIVE_DIR / "ALERTS.md"

# ★ 漏跑判据：这些步骤每一轮都必须被显式登记（ok / fail / skip 三选一）。
#   顺序即上游→下游的真实依赖顺序。
REQUIRED_STEPS = ("limit_up", "theme_pick", "playbook", "settle", "snapshot", "smoke")

_STATUS_CN = {"ok": "成功", "fail": "失败", "skip": "跳过（已说明原因）"}


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _load(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def _append(line: dict) -> None:
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    with JSONL.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")


def begin() -> dict:
    """开一轮新运行。把上一轮快照归档进 JSONL 后重置状态。"""
    prev = _load(SNAP, None)
    if prev:
        _append({"kind": "run_end", **{k: prev.get(k) for k in
                                      ("run_id", "started_at", "steps")}, "at": str(_now())})
    run_id = _now().strftime("%Y%m%dT%H%M%S")
    st = {"run_id": run_id, "started_at": str(_now()), "steps": {}}
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    SNAP.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    _append({"kind": "run_begin", "run_id": run_id, "at": str(_now())})
    return st


def record(step: str, status: str, detail: str) -> dict:
    """登记一步的结果。没有 --begin 过也能用（自动补一个 run）。"""
    if status not in _STATUS_CN:
        raise SystemExit(f"[guard] 非法 status={status}，只能是 {list(_STATUS_CN)}")
    st = _load(SNAP, None) or begin()
    st.setdefault("steps", {})[step] = {
        "status": status, "detail": detail, "at": str(_now())}
    st["updated_at"] = str(_now())
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    SNAP.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    _append({"kind": "step", "run_id": st.get("run_id"), "step": step,
             "status": status, "detail": detail, "at": str(_now())})
    return st


def _last_ok_end() -> str | None:
    """从 JSONL 里找到**最近一次全部步骤都 ok/skip 的运行**的开始时间。"""
    if not JSONL.exists():
        return None
    last_begin: dict[str, str] = {}
    steps: dict[str, dict[str, str]] = {}
    for ln in JSONL.read_text(encoding="utf-8").splitlines():
        try:
            o = json.loads(ln)
        except json.JSONDecodeError:
            continue
        rid = str(o.get("run_id") or "")
        if not rid:
            continue
        if o.get("kind") == "run_begin":
            last_begin[rid] = str(o.get("at") or "")
        elif o.get("kind") == "step":
            steps.setdefault(rid, {})[str(o.get("step"))] = str(o.get("status") or "")
        elif o.get("kind") == "run_end":
            st = {k: (v or {}).get("status") for k, v in (o.get("steps") or {}).items()}
            steps.setdefault(rid, {}).update({k: str(v) for k, v in st.items() if v})
    ok = [rid for rid, m in steps.items()
          if m and all(v in ("ok", "skip") for v in m.values())]
    if not ok:
        return None
    ok.sort(key=lambda r: last_begin.get(r, ""))
    return last_begin.get(ok[-1]) or None


def check(max_silence_hours: float) -> tuple[bool, list[str], dict]:
    st = _load(SNAP, None) or {}
    steps = st.get("steps") or {}
    problems: list[str] = []

    # A. 有失败步骤
    failed = sorted(k for k, v in steps.items() if v.get("status") == "fail")
    for k in failed:
        problems.append(f"[步骤失败] {k} —— {steps[k].get('detail', '')}")

    # B. 漏跑（未登记的必跑步骤）
    missing = [s for s in REQUIRED_STEPS if s not in steps]
    if missing:
        problems.append(f"[漏跑] 本轮未登记步骤：{'、'.join(missing)}"
                        f"（必跑步骤为 {'、'.join(REQUIRED_STEPS)}；"
                        f"确实不需要请显式 `--status skip` 并说明原因）")

    # C. 距上次健康运行过久
    last = _last_ok_end()
    silence_h = None
    if last:
        try:
            silence_h = (_now() - datetime.fromisoformat(last)).total_seconds() / 3600.0
        except ValueError:
            silence_h = None
    if silence_h is None:
        # 没有任何历史成功记录：只有在本轮也不健康时才当作问题，避免首次运行误报
        if problems:
            problems.append("[无历史] 从未有过完整健康运行（heartbeat.jsonl 无成功记录）")
    elif silence_h > max_silence_hours:
        problems.append(f"[长时间未成功] 距上次健康运行 {silence_h:.1f}h "
                        f"> 阈值 {max_silence_hours:.0f}h")

    info = {"run_id": st.get("run_id"), "started_at": st.get("started_at"),
            "n_steps": len(steps), "failed": failed, "missing": missing,
            "last_ok_at": last, "silence_hours": (round(silence_h, 1) if silence_h else None),
            "checked_at": str(_now())}
    return (not problems), problems, info


def _write_alerts(problems: list[str], info: dict) -> None:
    lines = ["# ⚠ quant-dragon 每日任务告警", "",
             f"- 判定时间：{info['checked_at']}",
             f"- run_id：{info.get('run_id')}",
             f"- 距上次健康运行：{info.get('silence_hours')} 小时", ""]
    lines += [f"{i}. {p}" for i, p in enumerate(problems, 1)]
    lines += ["", "## 修法（顺序不可颠倒）", "",
              "1. `E:/anaconda3/python.exe -m scripts.check_freshness --date YYYYMMDD` 只读体检；",
              "2. 按 `limit_up.engine` → `theme_pick` → `build_playbook` → `settle_playbook` 顺序重跑；",
              "3. 重跑 `scripts/smoke.py --date YYYYMMDD` 做端到端断言；",
              "4. 每一步都回到本脚本登记（`--step ... --status ...`）。", ""]
    ALERTS.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="每日任务心跳与失败告警")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--begin", action="store_true", help="开一轮新运行")
    g.add_argument("--step", help="登记某一步的名字")
    g.add_argument("--check", action="store_true", help="判定是否需要告警")
    ap.add_argument("--status", choices=list(_STATUS_CN), help="配合 --step")
    ap.add_argument("--detail", default="", help="配合 --step")
    ap.add_argument("--max-silence-hours", type=float, default=80.0,
                    help="距上次健康运行超过该小时数即告警（默认 80，覆盖周末 72h + 余量）")
    args = ap.parse_args()

    if args.begin:
        st = begin()
        print(f"[guard] 开一轮 run_id={st['run_id']}，必跑步骤：{'、'.join(REQUIRED_STEPS)}")
        return 0

    if args.step:
        if not args.status:
            print("[guard] --step 必须配 --status ok|fail|skip", file=sys.stderr)
            return 2
        st = record(args.step, args.status, args.detail)
        print(f"[guard] {args.step} = {_STATUS_CN[args.status]}"
              f"{'　' + args.detail if args.detail else ''}"
              f"（本档已登记 {len(st.get('steps') or {})}/{len(REQUIRED_STEPS)} 步）")
        return 0

    ok, problems, info = check(args.max_silence_hours)
    if ok:
        print(f"[guard] ✓ 本轮健康（{info['n_steps']} 步全非 fail，无漏跑；"
              f"距上次健康运行 {info['silence_hours']}h）")
        if ALERTS.exists():
            ALERTS.unlink()  # 恢复正常就清掉旧告警，避免狼来了
        print("ALERT_NEEDED=0")
        return 0

    _write_alerts(problems, info)
    print(f"[guard] ✗ 需要告警（{len(problems)} 条）：")
    for i, p in enumerate(problems, 1):
        print(f"    {i}. {p}")
    print(f"[guard] 告警清单已写入 {ALERTS}")
    for p in problems:
        print(f"ALERT: {p}")
    print("ALERT_NEEDED=1")
    return 1


if __name__ == "__main__":
    sys.exit(main())
