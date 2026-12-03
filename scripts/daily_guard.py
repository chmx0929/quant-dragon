#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 每日任务心跳与失败告警（P1-E，2026-10-01）。

为什么需要
----------
定时任务（automation `8c7c5b5e`，每工作日 **08:05**；08:25 另有补跑守护 `7466e09a`）是**无人值守**的。
（历史：旧任务 `e4f5a7e4` 为 09:00，已于 2026-11 变更，此处按现状更新。）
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

    # ④ ★ 独立看门狗（**另一个自动化**调用，与上面三步无关）
    E:/anaconda3/python.exe scripts/daily_guard.py --watchdog

`--check`     退出码：**0 = 健康；1 = 需要告警**；打印 `ALERT_NEEDED=0/1`。
`--watchdog`  退出码相同；打印 `WATCHDOG_ALERT_NEEDED=0/1`，写 `data/live/watchdog.json`。

健康判据（任一不满足即告警）
----------------------------
A. 本轮**所有已登记步骤**都不为 `fail`；
B. 本轮**必须包含 `REQUIRED_STEPS` 的全部步骤**（漏跑即告警 —— 静默跳过最危险）；
C. 距离上一次健康运行不超过 `--max-silence-hours`（默认 80h，覆盖周末 72h + 余量）；
D. ★ **冻结体系无内容漂移**（P1-2，2026-10-04）—— 已封存产物的内容与指纹不一致
   ⇒ 说明「已过去交易日的产物被改写了」。（只看 `drifted`，不看 `unsealed`：
   后者在检测型覆盖的目录上每天都有，并入会变成噪声。）
E. ★ **机械生成物与代码一致**（P1-2 补强，2026-10-06）—— `scripts/README.md`
   （`scripts/` 活性清单）必须与代码现状一致；它是「某个脚本能不能删」的权威答案，
   陈旧等于给出**静默的假信息**。放在 `--check` 里而不是新增 `--step`，
   是为了获得「必跑」语义而**不必改应用侧的自动化提示词**。

产出
----
- `data/live/heartbeat.jsonl`  每步一行，append-only，历史全留；
- `data/live/heartbeat.json`   最近一次运行的汇总快照（人/机快速读）；
- `data/live/ALERTS.md`        需要告警时的醒目清单（人可读）；
- `data/live/watchdog.json`    **独立看门狗**最近一次判定（与心跳文件分开，见下）。

★★ 「独立性」为什么是必需的（P0-2，2026-10-04）
------------------------------------------------
上面 A/B/C 三条判据全部要在**本轮已经跑起来**的前提下才有意义 ——
而 `--check` 被设计成由主流水线**自己在最后一步**调用。
于是存在一个致命盲区：**主流水线整体没跑 / 半路中断 / 自动化被停用** ⇒
没人调用 `--check` ⇒ **没有任何代码路径会报警**。
「监测者与被监测者是同一个进程」= 它死了就没人发现它死了。

故新增 `--watchdog`：**不假设任何「本轮」状态**，只读心跳文件的
**最后一次活动时间**，判断「今天是工作日、但心跳今天没更新过」。
它可以（也应该）放在**另一个独立的自动化**里、在别的时点运行 ——
这是主流水线整体挂掉时**唯一**还能报警的路径。

★ 关于邮件告警（2026-10-04 实测更正）
------------------------------------
之前此处写「本机 Agent 邮箱当前**未开通**」。实测结论要分两层说：
- Agent Mail **连接器已连通**（会话 connector 状态为 connected）；
- 但**邮箱本体尚未开通**：调用 `GetMe` 返回 `{"_agentmail_meta":{"status":"not_bound"}}`，
  服务端提示「Agent 邮箱尚未开通，请引导用户在开通面板中完成开通」。
⇒ 所以**邮件目前仍不可用**，原判断结果没错、理由不同。
   本脚本**只**产出 `ALERT:` 行与 `ALERTS.md`；把 `ALERT:` 行转成邮件**由编排层
   （自动化 prompt）决定**。自动化 prompt 已写明「邮箱未开通/不可用则只在回复里
   高亮，不要卡住」—— 在邮箱开通之前，**回复本身**就是有效告警通道。
   邮箱开通后无需改本脚本，prompt 里的分支会自动生效。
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
# ★ 看门狗**另写一个文件**，绝不写回心跳 —— 否则它会「自己给自己续命」，
#   把该报的「主流水线没跑」掩盖掉（这正是独立性要求的一部分）。
WATCHDOG = LIVE_DIR / "watchdog.json"

# ★ 漏跑判据：这些步骤每一轮都必须被显式登记（ok / fail / skip 三选一）。
#   顺序即上游→下游的真实依赖顺序。
#   ★ 2026-10-13：`theme_pick` → `pick`。选股/推荐出口统一到 `engine.pick`
#     （它内部就是 theme_pick 引擎，并额外产出 `theme_pick_<date>.json` 口径产物
#     与统一报告），故不再单独登记 `theme_pick` 一步。
#   ★ 2026-10-22：主流水线一体化改造 —— 09:00 自动化由「编排层逐句调六步」（该时间已于 2026-11-05 改为 08:05）
#     改为**单一入口 `scripts/daily_panorama.py`**（选股→取数→指标→报告→结论）。
#     旧的 `limit_up/playbook/settle/snapshot/smoke` 六步不再由自动化逐句调用，
#     而 `daily_panorama.py` 内部**不登记心跳** ⇒ 心跳与主流水线脱节（曾致看门狗
#     结构性误报，最终看门狗于 10-22 删除）。故本清单对齐 `daily_panorama.py`
#     的真实核心阶段（详见其 main() 的登记点），`settle/oversold` 仅在收盘后
#     执行、**不进必跑清单**（否则盘前/盘中必然误报「漏跑」）。
REQUIRED_STEPS = ("pick", "fetch", "analyze", "report")

_STATUS_CN = {"ok": "成功", "fail": "失败", "skip": "跳过（已说明原因）"}

#: ★ 策略冻结期阈值（P2-1，2026-10-04）—— 已平仓的**实盘/影子盘**样本达到该笔数前，
#:   只允许「工程与监控类」改动，不许再调选股规则 / 几何 / 池只数 / 仓位档位。
#:   ★ 这是**人工风险偏好**，不是拟合出来的参数（本项目已证：网格扩容会涌现假冠军）。
#:   为何是 20：主路径回测 100 笔 / 666 个交易日 ≈ 每 6.6 个交易日 1 笔
#:   ⇒ 20 笔约需 4~5 个月。够长到能看出「实盘是否与回测同向」，
#:   又不至于长到让监控与修 bug 都被迫停摆。可按用户风险偏好调整。
SAMPLE_TARGET = 20

#: ★★ 冻结期的**政策开关**（2026-10-13）：用户明确指示「取消纪律 31（=本项目的策略冻结期），
#:   冻结期内可以动」⇒ 置 True。**这与「样本进度」是两回事**：
#:   · `SAMPLE_TARGET` / `sample_progress()` 仍照旧输出（它决定「改进结论有多可信」）；
#:   · `FREEZE_LIFTED` 只决定「允不允许改策略参数」。
#:   ⚠️ 取消冻结 ≠ 取消取证：任何参数偏离默认仍须先回测证明正增量 + 交代代价（纪律 17/18/29）。
FREEZE_LIFTED = True
FREEZE_LIFTED_NOTE = "冻结已由用户取消(2026-10-13)⇒允许改参数，但须先回测证明正增量"
#: 结算文件（读每日已平仓笔数，用于样本进度）
SETTLE_FILE = DATA_DIR / "live" / "settlement.jsonl"


def sample_progress() -> dict:
    """★ 策略冻结期的**样本进度**（P2-1）：已平仓明细笔数 / `SAMPLE_TARGET`。

    读 `data/live/settlement.jsonl`，按 `details[].status == "closed"` 计数
    （**不是**读 `n_closed` 字段本身 —— 那是各日自述值，逐日累加口径可能与明细不符；
    明细是事实，自述是摘要，事实优先）。

    边界：文件缺失 / 解析失败一律返回 `n_closed=0`（样本不足 ⇒ 冻结继续），
    **fail-closed**：宁可多冻结，不可因读不到就把闸门放开。
    """
    n = 0
    days = 0
    if SETTLE_FILE.exists():
        for ln in SETTLE_FILE.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            try:
                rec = json.loads(ln)
            except json.JSONDecodeError:
                continue
            days += 1
            n += sum(1 for x in (rec.get("details") or [])
                     if isinstance(x, dict) and x.get("status") == "closed")
    return {"n_closed": n, "target": SAMPLE_TARGET, "settle_days": days,
            "frozen": n < SAMPLE_TARGET,
            "remaining": max(0, SAMPLE_TARGET - n)}


def _now() -> datetime:
    """当前时间（**截到秒**）—— 心跳文件名/run_id 都用它，必须去掉微秒才可复现。"""
    return datetime.now().replace(microsecond=0)


def _load(path: Path, default):
    """读 JSON 状态文件；不存在或损坏返回 `default`（心跳不能因为坏文件而崩）。"""
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def _append(line: dict) -> None:
    """向 `heartbeat.jsonl` 追加一行事件（`run_begin` / `run_end` / 步骤流水）。"""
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
    # ★ 2026-11-03：**按日留档**。`heartbeat.json`（SNAP）是单份快照，
    #   当天后续任何一次运行都会把它覆盖 ⇒ 早盘 08:30 那次的步骤状态事后查不到
    #   （2026-11-02 实测：白天跑 3 次后，SNAP 里只剩 21:38 那轮）。
    #   `heartbeat.jsonl` 虽有全量，但按 run_id 人工拼很痛苦。这里按日期分文件、
    #   以 run_id 为键留存每轮的完整步骤，专门用来回答「今早那次跑全了吗」。
    try:
        _day = str(st.get("started_at") or _now())[:10].replace("-", "")
        _dp = LIVE_DIR / f"heartbeat_{_day}.json"
        _runs: dict = {}
        if _dp.exists():
            try:
                _runs = json.loads(_dp.read_text(encoding="utf-8")) or {}
            except (ValueError, OSError) as e:
                print(f"[guard] 按日心跳不可读，重建（{type(e).__name__}）", file=sys.stderr)
                _runs = {}
        _runs[str(st.get("run_id") or "run")] = {
            "started_at": st.get("started_at"),
            "updated_at": st.get("updated_at"),
            "steps": dict(st.get("steps") or {}),
        }
        _dp.write_text(json.dumps(_runs, ensure_ascii=False, indent=2, sort_keys=True),
                       encoding="utf-8")
    except OSError as e:
        print(f"[guard] 按日心跳写失败（{type(e).__name__}），不影响主流程", file=sys.stderr)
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


def _freeze_drift() -> tuple[list[str], dict]:
    """★ P1-2（2026-10-04）：把冻结体系的**内容漂移**并入每日告警。

    只报 `drifted`（**有指纹但内容已变** ⇒ 已封存产物被改写 —— 真信号），
    **不报** `unsealed`（已封存但无指纹）：
    后者在「检测型覆盖」（见 `datahub/freeze.DEFAULT_TARGETS`）的目录上
    **每天都会出现**，一旦并入就会把告警变成噪声（狼来了），
    反而会淹掉真正的失败。要看全量请跑 `python -m datahub.freeze --check`。
    """
    try:
        from datahub import freeze as _FZ
        r = _FZ.check()
    except Exception as e:  # noqa: BLE001
        # 冻结体系本身出问题不该让心跳判定崩掉；记为一条独立问题（fail-visible）。
        return ([f"[冻结体检失败] {type(e).__name__}: {str(e)[:80]}"],
                {"error": True})
    probs = [f"[内容漂移] {x['file']} 与已封存版本不一致"
             f"（restatements={x['restatements']}，written_at={x['written_at']}）"
             for x in (r.get("drifted") or [])]
    return probs, {"n_freeze_files": r.get("n_files"),
                   "n_drifted": len(r.get("drifted") or [])}


def _index_sync() -> tuple[list[str], dict]:
    """★ P1-2 机制补强（2026-10-06）：把「机械生成物与代码脱节」并入每日告警。

    为什么放在**这里**而不是新增一个 `--step`：
      `scripts/README.md` 是「代码结构 + 文档收录」的**纯函数** ⇒ **任何一次改动
      都可能让它失效**（新增脚本、甚至只是新增一处跨文件引用都会翻转某行）。
      若靠「流水线里加一步」来校验，就必须改**应用侧的自动化提示词**；
      而 `--check` 本身是每次必跑且**已经在看门狗保护下**的，把这条校验并进来
      即可获得「必跑」语义，不需要动任何外部接线。

    ★ 失败即 `problems`（fail-closed）：清单陈旧意味着「能不能删脚本」这份
      权威答案已经不可信 —— 那是**静默**的假信息，比没有清单更危险。
    """
    try:
        from scripts.gen_scripts_index import check_sync
        ok, note = check_sync()
    except Exception as e:  # noqa: BLE001
        return ([f"[清单校验失败] {type(e).__name__}: {str(e)[:80]}"],
                {"error": True})
    if ok:
        return [], {"in_sync": True}
    return ([f"[清单陈旧] {note} —— 重跑 "
             f"`E:/anaconda3/python.exe scripts/gen_scripts_index.py`"],
            {"in_sync": False, "note": note})


def check(max_silence_hours: float, with_freeze: bool = True,
          with_index: bool = True
          ) -> tuple[bool, list[str], dict]:
    """判定本轮是否需要告警：A 有 fail 步骤 / B 必跑步骤漏跑 / C 静默超时 / D 冻结体检 /
    E 脚本清单陈旧 / F 推荐台账体检。

    返回 `(ok, problems, info)`；`ok=False` 时 `problems` 里每条都是可执行的问题描述。
    ★ 判据**可以增删，但条目数变化即判据集变了** —— 必须同步 README 与自检。
    """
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

    # D. 冻结体系内容漂移（P1-2）
    freeze_info: dict = {}
    if with_freeze:
        fz_probs, freeze_info = _freeze_drift()
        problems.extend(fz_probs)
    info["freeze"] = freeze_info

    # E. 机械生成物与代码一致性（P1-2 机制补强）
    index_info: dict = {}
    if with_index:
        idx_probs, index_info = _index_sync()
        problems.extend(idx_probs)
    info["index"] = index_info

    # F. 推荐台账体检（2026-11-14 接入：`check_track_ledger` 早已写好但**从未被调用**）
    #   滞后阈值放宽到 10 天：A 股最长假期约 9 天，用 5 天会在春节/国庆误报。
    ledger_probs = check_track_ledger(max_lag_days=10)
    problems.extend(ledger_probs)
    info["track_ledger"] = {"ok": not ledger_probs, "problems": ledger_probs}

    # ★ 策略冻结期样本进度（P2-1）—— 只作**信息**输出，**不**进 problems：
    #   样本不足是**预期状态**而非故障；把它做成告警只会天天响（狼来了）。
    info["sample"] = sample_progress()
    return (not problems), problems, info


def _last_activity() -> str | None:
    """心跳的**最后一次活动时间**（`YYYY-MM-DD HH:MM:SS`）。

    优先 `heartbeat.json.updated_at`（`record()` 每次都刷新），
    缺失则回退 `started_at`，再缺则回退到 JSONL 最后一行的 `at`。
    """
    st = _load(SNAP, None) or {}
    for k in ("updated_at", "started_at"):
        if st.get(k):
            return str(st[k])
    if JSONL.exists():
        for ln in reversed(JSONL.read_text(encoding="utf-8").splitlines()):
            try:
                at = json.loads(ln).get("at")
            except json.JSONDecodeError:
                continue
            if at:
                return str(at)
    return None


def watchdog(now: datetime | None = None) -> tuple[bool, list[str], dict]:
    """★ 独立看门狗（P0-2，2026-10-04）：只判「今天是工作日、心跳今天却没更新过」。

    与 `check()` 的分工（这是本函数存在的**唯一理由**）
    -------------------------------------------------
    · `check()` 判「**本轮**是否 fail / 漏跑」—— 它需要本轮已经跑起来，
      因此只能由主流水线**自己在最后一步**调用。
      主流水线整体没跑（自动化被停用 / 机器关机 / 半路中断）⇒ 无人调用 ⇒ 无人告警。
    · `watchdog()` **不依赖任何「本轮」状态**，只读心跳文件的最后活动时间 ⇒
      可以放在**另一个独立自动化**里。**这是主流水线整体挂掉时唯一能报警的路径。**

    判据刻意只有一条：`last_activity` 的**日期** < 今天（且今天是 Mon~Fri）。
    · 用「日期」而非「小时数」：主流水线每工作日 08:05 跑、周末不跑，
      用小时阈值在**周一必然误报**（周五 08:05 → 周一 11:00 已隔 75h）。
    · 用 **weekday(Mon~Fri)** 而非交易日历：主流水线**在非交易日也会跑**并把
      6 步全记 `skip`（心跳照样更新）⇒ 用日历反而引入新的耦合与故障点。

    `now` 只为**测试**注入固定时钟（判据依赖星期几，无法靠「用真实时钟」覆盖）。
    注意：注入的是**同一个函数**的时钟，不是测试里另立第二个日期来源（纪律 27）。
    """
    now = now or _now()
    today = now.strftime("%Y%m%d")
    is_workday = now.weekday() < 5  # Mon=0 … Fri=4
    last = _last_activity()
    last_day = None
    if last:
        try:
            last_day = datetime.fromisoformat(last).strftime("%Y%m%d")
        except ValueError:
            last_day = None

    problems: list[str] = []
    if not is_workday:
        pass  # 周末不判（主流水线周末本就不跑）
    elif last is None:
        problems.append("[看门狗] 从未有任何心跳记录"
                        "（heartbeat.json 与 heartbeat.jsonl 均无活动时间）")
    elif last_day is not None and last_day < today:
        problems.append(
            f"[看门狗] 今天是工作日（{today}），但心跳最后一次活动是 **{last}** —— "
            f"主流水线今天**完全没有跑**（不是「跑了但失败」，是根本没启动）。"
            f"请先确认自动化「A股龙头战法系统:每交易日09:00…」是否被停用、机器是否关机")

    info = {"checked_at": str(now), "today": today, "is_workday": is_workday,
            "last_activity": last, "last_activity_day": last_day}
    return (not problems), problems, info


def _write_alerts(problems: list[str], info: dict) -> None:
    """把告警写成 `ALERTS.md`（含判定时间/run_id/静默时长 + **修法顺序**）。

    ★ 修法顺序不可颠倒（engine → pick → build_playbook → settle_playbook）：
      上游没修好就重跑下游，只会产出「看起来自洽但过期」的产物。
    """
    lines = ["# ⚠ quant-dragon 每日任务告警", "",
             f"- 判定时间：{info['checked_at']}",
             f"- run_id：{info.get('run_id')}",
             f"- 距上次健康运行：{info.get('silence_hours')} 小时", ""]
    lines += [f"{i}. {p}" for i, p in enumerate(problems, 1)]
    lines += ["", "## 修法（顺序不可颠倒）", "",
              "1. `E:/anaconda3/python.exe -m scripts.check_freshness --date YYYYMMDD` 只读体检；",
              "2. 按 `limit_up.engine` → `engine.pick` → `build_playbook` → `settle_playbook` 顺序重跑；",
              "   （★ 2026-10-13 起选股出口统一为 `engine.pick`，它同时写 `theme_pick_<date>.json`）",
              "3. 重跑 `scripts/smoke.py --date YYYYMMDD` 做端到端断言；",
              "4. 每一步都回到本脚本登记（`--step ... --status ...`）。", ""]
    ALERTS.write_text("\n".join(lines), encoding="utf-8")


def check_track_ledger(max_lag_days: int = 5) -> list[str]:
    """台账体检：① 文件存在且可解析；② 最后结算日不落后最近交易日太多。

    ★ 2026-11-05 新增（审计 P0-3）：`data/live/track_state.json` 是不可重建的实盘事实，
      此前既不在冻结体系、也不进每日体检 —— 坏了没人知道。
    """
    import json as _json
    from datetime import datetime as _dt
    probs: list[str] = []
    fp = ROOT / "data" / "live" / "track_state.json"
    if not fp.exists():
        return ["台账 track_state.json 不存在（18:30 跟踪任务可能从未跑过）"]
    try:
        d = _json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"台账不可解析（{type(e).__name__}）：{fp.name}"]
    closed = d.get("closed") or []
    pos = d.get("positions") or []
    if closed:
        last = max(str(c.get("exit_date") or "") for c in closed)
        if len(last) == 8 and last.isdigit():
            try:
                lag = (_dt.now() - _dt.strptime(last, "%Y%m%d")).days
                if lag > max_lag_days:
                    probs.append(f"台账最后结算日 {last}，已落后 {lag} 天"
                                 f"（阈值 {max_lag_days}；检查 18:30 任务）")
            except ValueError:
                probs.append(f"台账最后结算日 {last} 不是合法日期（YYYYMMDD），无法判断滞后")
    if not closed and not pos:
        probs.append("台账为空（既无持仓也无结算记录）")
    return probs


def main() -> int:
    """CLI：心跳登记与告警判定（`--begin` / `--step...--status` / `--check` / `--watchdog`）。

    ★ **登记与 `--check` 必须严格串行**：并行会让 check 读到半写状态，误报漏跑并写脏
      `ALERTS.md`（2026-10-22 实测踩坑）。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="每日任务心跳与失败告警")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--begin", action="store_true", help="开一轮新运行")
    g.add_argument("--step", help="登记某一步的名字")
    g.add_argument("--check", action="store_true", help="判定是否需要告警")
    g.add_argument("--watchdog", action="store_true",
                   help="★ 独立看门狗：只判「今天是工作日、心跳今天却没更新过」"
                        "（不依赖本轮状态，供**另一个**自动化调用）")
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

    if args.watchdog:
        ok, problems, info = watchdog()
        LIVE_DIR.mkdir(parents=True, exist_ok=True)
        WATCHDOG.write_text(json.dumps(
            {**info, "alert_needed": (not ok), "problems": problems},
            ensure_ascii=False, indent=2), encoding="utf-8")
        if ok:
            state = "工作日" if info["is_workday"] else "非工作日（不判）"
            print(f"[watchdog] ✓ 心跳正常（{state}；最后活动 {info['last_activity']}）")
            print("WATCHDOG_ALERT_NEEDED=0")
            return 0
        print(f"[watchdog] ✗ 主流水线疑似**整体未运行**（{len(problems)} 条）：")
        for i, p in enumerate(problems, 1):
            print(f"    {i}. {p}")
        print(f"[watchdog] 判定已写入 {WATCHDOG}"
              f"（注意：**不**写回 heartbeat，以免掩盖真实断档）")
        for p in problems:
            print(f"ALERT: {p}")
        print("WATCHDOG_ALERT_NEEDED=1")
        return 1

    ok, problems, info = check(args.max_silence_hours)
    if ok:
        _fz = info.get("freeze") or {}
        _ix = info.get("index") or {}
        _sp = info.get("sample") or {}
        _ix_txt = ("清单与代码一致" if _ix.get("in_sync")
                   else ("清单校验失败" if _ix.get("error") else "清单陈旧"))
        # ★ 2026-10-13：「冻结期的**政策**」与「样本进度」是两回事。
        #   政策已由用户明确取消（见 MEMORY 纪律 29）⇒ 不再用样本数自动推导「不许改参数」。
        #   样本进度照旧输出（它仍是判断改进可信度的关键信息）。
        _st = (FREEZE_LIFTED_NOTE if FREEZE_LIFTED
               else ("仍冻结，只做工程与监控改动" if _sp.get("frozen") else "已达标，可评估策略改动"))
        _freeze_txt = (f"策略冻结：实盘样本 {_sp.get('n_closed')}/{_sp.get('target')}（{_st}）")
        print(f"[guard] ✓ 本轮健康（{info['n_steps']} 步全非 fail，无漏跑；"
              f"距上次健康运行 {info['silence_hours']}h；"
              f"冻结产物 {_fz.get('n_freeze_files', '?')} 个 / 漂移 {_fz.get('n_drifted', '?')} 个；"
              f"{_ix_txt}）")
        print(f"[guard] {_freeze_txt}")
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
