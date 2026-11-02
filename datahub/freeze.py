#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""派生物内容冻结 —— 同一交易日的产物不允许被**静默**重写。

为什么需要它（2026-10-03 实测硬证据）
------------------------------------
基准日同为 `20260930`，相隔 42 分钟跑两次每日流水线：

    已提交 886cb56 的版本（generated_at 2026-10-02T08:29:28）
        playbook 13 只，题材 {东数西算, 医疗服务, 家用电器, 房地产, 水利, 电池}
    被流水线覆盖的版本（09:11:48）
        playbook 14 只，题材 {AI视频, 东数西算, 家用电器, 房地产, 机器人概念, 水利}

同批被改写的还有 `data/limit_up/ladder_20260930.json`、
`reports/theme_pick_20260930.json`、`data/news/news_2026-09-30.jsonl`、
`data/member_snapshots/ths_20260930.json`。

根因都在**输入侧**，不在计算侧：
  1. 消息走滚动窗口采集（`pro.news()` 不可回补）⇒ 越晚跑拿到越多；
  2. 成分快照按「跑的那天」拉取 ⇒ `ths_member` 返回的是**当前**成分。

后果极隐蔽：**已经交付、可能已被照着下单的计划书，被后来的重跑悄悄改写**，
而报告本身（时间戳、字段、格式）看不出任何异常。

做法
----
每写一个派生文件，就在旁边落一份 sidecar 指纹 `<artifact>.fingerprint`
（★ 后缀**不带** `.json` —— 见下方常量的说明：`.json` 结尾会被通配吞掉）：

    {"label": ..., "artifact": ..., "sha1": ..., "bytes": ...,
     "written_at": ..., "first_written_at": ..., "restatements": N}

写入时比较 sha1：
  - 无变化                     → `same`（不重写，保留 mtime）
  - 允许写                     → `written` / `overwritten`（restatements+1）
  - **已封存 ∧ 内容变了**       → `refused`（**保留旧文件**，打印告警，记流水）
  - 已封存 ∧ 从未封存过         → `sealed-existing`（就地封存**旧**内容，拒绝新内容）
  - `force=True`               → `overwritten` 并记一条 `forced` 流水

★ **sidecar 而不是把指纹塞进文件本身**：产物结构零改动 ⇒ 所有既有读取方零改动。
★ **拒绝而不是「写一份新的版本」**：本项目的失效模式是**静默改写**，不是丢数据。
  「保留旧值 + 大声告警 + 留痕」把决定权交回人手里；要改就显式 `--force-refreeze`。

「已封存」的判据（★ 这里是唯一容易写错的地方）
--------------------------------------------
    sealed  ⇔  artifact_date < today

**刻意不用** `artifact_date < 最近已完成交易日`：长假期间「最近已完成交易日」会一直
停在节前那天，用它当判据会把**节后第一天的正常运行**也误判成事后改写。
用「今天」则天然满足：当天可以随便重跑（盘中重跑是流水线的正常用法），
跨日就不许再改（那才是事后改写历史）。

用法
----
    python -m datahub.freeze --check              # 体检：哪些历史产物还没封存
    python -m datahub.freeze --conflicts          # 看改写冲突流水
    python -m datahub.freeze --seal <path>        # 为已存在产物就地补封（不修改内容）

环境变量 `QUANT_FREEZE=0` 可全局关闭冻结（仅排障用）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: 全局开关。生产默认开启；排障时可 `QUANT_FREEZE=0` 关闭。
ENV_SWITCH = "QUANT_FREEZE"
#: 改写冲突流水（每次拒绝/强制改写都追加一行，供审计与每日守卫读取）
CONFLICT_LOG = ROOT / "data" / "freeze" / "conflicts.jsonl"
#: **测试来源**的冲突记录单独落盘（`.log` 后缀，刻意不用 `.jsonl` —— 见本文件
#  关于「sidecar 后缀」的纪律）。生产日志必须保持「只有生产事件」，
#  否则测试噪音会把真实冲突淹掉（2026-10-06 实测：157 条噪音 vs 0 条真实）。
CONFLICT_LOG_TEST = ROOT / "data" / "freeze" / "conflicts-selftest.log"
#: sidecar 后缀。
# ★★ **绝不能以 `.json` 结尾**（2026-10-03 实测踩坑）：`theme_pick_*.json` /
#    `playbook_*.json` / `ladder_*.json` 这些通配会把 `xxx.json.fingerprint.json`
#    一起吞掉 —— `scripts/smoke.py` 真的把指纹文件当成了产物去解析，
#    `settle_playbook` 排序后也会取到指纹文件。**派生物污染下游**正是本项目最防的事，
#    所以后缀用不带扩展名的 `.fingerprint`。
SUFFIX = ".fingerprint"

STATUS_WRITTEN = "written"
STATUS_SAME = "same"
STATUS_OVERWRITTEN = "overwritten"
STATUS_SEALED_EXISTING = "sealed-existing"
STATUS_REFUSED = "refused"

#: 「未写入」的两种终态 —— 调用方据此判断**磁盘上的旧文件仍是有效的**，
#: 不要再去改 `_file` / 不要假装写成功了。
REFUSED_STATUSES = (STATUS_REFUSED, STATUS_SEALED_EXISTING)

#: JSON 产物里天然每次都会变、**不应**参与「内容是否变化」判断的字段。
#: 不含它 ⇒ 任何一次重跑都会因时间戳被判成「内容变了」，封存机制会退化成
#: 「凡重跑必拒绝」，既吵又没用。
VOLATILE_KEYS = ("generated_at",)

#: 体检默认扫描的产物集合（glob 相对 ROOT）
# ★ P1-2（2026-10-04）扩展：原集合只覆盖 P0-2 已接线的 5 类，
#   `data/stages/`、`data/levels/`、`data/concepts/`、`data/live/` **全在冻结之外**
#   —— 它们同样会被「重跑已过去交易日」悄悄改写（与 P0-2 事故同源），
#   且 `live_<date>_<HHMM>.json` 是**盘中快照**，事后无法重建、价值尤其高。
DEFAULT_TARGETS = (
    "data/limit_up/ladder_*.json",
    "reports/theme_pick_*.json",
    "reports/playbook_*.json",
    "data/news/news_*.jsonl",
    "data/member_snapshots/ths_*.json",
    # ↓ P1-2 新增
    "data/stages/stage_*.json",
    "data/levels/levels_*.json",
    "data/levels/low_absorb_*.json",
    "data/concepts/zhongjun_*.json",
    "data/live/live_*.json",
    # ↓ P1-E 新增（2026-10-06）：按日命名、会被重跑覆盖的生产落盘。
    #   用 `[0-9]` 字符类精确锁定「日期命名」，避免命中 `ma_timing_fwd10.json`
    #   这类非日期命名（`date_of()` 对它们返回空串 ⇒ 会被误判成"已封存"）。
    "reports/candidates_[0-9]*.json",
    "reports/daily_[0-9]*.json",
    "reports/ma_timing_[0-9]*.json",
)

#: **显式排除**清单（P1-E）：同样是 `write_text` 落盘，但**刻意不冻结**。
#  ★ 为什么要写成清单：纪律要求「豁免必须是清单，不得用 `continue` 静默跳过」——
#    静默跳过会让「冻结覆盖到哪几类」这个结论失去准确范围。
EXCLUDED_TARGETS = {
    "logs/connector_health_*.json":
        "连接器体检**诊断日志**（文件名带秒级时间戳、含 volatile `checked_at`、"
        "落在 gitignore 的 logs/）—— 不是「某个交易日的交付件」，冻结无意义。",
}

#: 体检时跳过的文件名标记（备份件 / 盘中件不是「某日的正式产物」）
# ★ 只允许存在**一份**（此前本文件里重复定义了两次、第二份静默覆盖第一份 ——
#   改第一份不生效，是典型的「改了但没生效」陷阱）。
SKIP_MARKERS = ("bak", "pre-rerun", "intraday", ".fingerprint.")

#: 从文件名里抽「所属交易日」的规则（前缀 → 正则形式的前缀）
# ★ P1-2 新增 `stage_` / `levels_` / `low_absorb_` / `zhongjun_` / `live_`。
# ★ P1-E 新增 `candidates_` / `daily_` / `ma_timing_` —— 漏加前缀会让 `date_of()`
#   返回空串 ⇒ `is_sealed()` 判成「已封存」⇒ 反而要求指纹（漏保护的另一种形态）。
_DATE_PREFIXES = ("ladder_", "theme_pick_", "playbook_", "news_", "ths_",
                  "stage_", "levels_", "low_absorb_", "zhongjun_", "live_",
                  "candidates_", "daily_", "ma_timing_")

#: `20260930` / `2026-09-30` 两种日期形态
_RE_D8 = re.compile(r"(?<!\d)(\d{8})(?!\d)")
_RE_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


# ============================================================ 基础哈希
def canonical(obj) -> str:
    """规范化 JSON 文本（键排序、无空白）—— 保证同内容同哈希。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def sha1_text(s: str) -> str:
    """UTF-8 文本的 sha1 十六进制（**先按 UTF-8 编码**，跨平台一致）。"""
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def sha1_bytes(b: bytes) -> str:
    """原始字节的 sha1 十六进制（非 JSON 产物用整文件字节哈希）。"""
    return hashlib.sha1(b).hexdigest()


def sha1_of_file(p) -> str | None:
    """整文件字节哈希；文件不存在/读不了返回 **None**（= 「没有可比对的旧内容」）。

    ★ 必须区分 None 与「哈希不等」：None 表示产物原本就不存在（补历史产物合法），
      哈希不等才表示「已有内容被改动」（要拒绝）。合并成假值会让两种情况混为一谈。
    """
    try:
        return sha1_bytes(Path(p).read_bytes())
    except OSError:
        return None


def strip_volatile(obj, drop_keys=VOLATILE_KEYS):
    """递归剔除易变字段后返回新对象（不改原对象）。"""
    if isinstance(obj, dict):
        return {k: strip_volatile(v, drop_keys) for k, v in obj.items()
                if k not in drop_keys}
    if isinstance(obj, list):
        return [strip_volatile(v, drop_keys) for v in obj]
    return obj


def sha1_of_json_file(p, drop_keys=VOLATILE_KEYS) -> str | None:
    """磁盘上 JSON 文件的「去易变字段」哈希。读不出/非 JSON 时回退到整文件哈希。"""
    try:
        obj = json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return sha1_of_file(p)
    return sha1_text(canonical(strip_volatile(obj, drop_keys)))


def enabled() -> bool:
    """冻结是否生效（环境变量 `QUANT_FREEZE`；**只有** 0/off/false/no/空 才关闭）。

    ★ 用「黑名单式关闭」而不是「白名单式开启」：默认必须保护，
      环境变量写错（如 `QUANT_FREEZE=No`）也应按关闭处理，但漏写必须是开启。
    """
    return os.environ.get(ENV_SWITCH, "1").strip().lower() not in (
        "0", "off", "false", "no", "")


def is_sealed(artifact_date, today: str | None = None) -> bool:
    """产物所属交易日是否已封存：`artifact_date < today`。

    ★ 空值 ⇒ 不封存（无法判定就放行，并在调用侧记 `artifact_date` 缺失）。
    """
    if not artifact_date:
        return False
    return str(artifact_date) < str(today or datetime.now().strftime("%Y%m%d"))


def date_of(path) -> str:
    """从产物文件名里抽所属交易日（抽不到返回空串）。

    ★ P1-2（2026-10-04）重写。原实现是「取前缀后前 10 个字符、剔掉非数字、取前 8 位」，
      对 `zhongjun_PCB_20260930.json` 会取到 `PCB_202609` ⇒ 只剩 6 位 ⇒ **返回空串**
      ⇒ 该文件 `is_sealed()` 恒为 False ⇒ **永远不会被封存**（静默漏保护）。
      改为「在文件名里找**最后一个** 8 位数字组」；`live_20260930_1331.json` 取到
      `20260930`（不是 `1331`，因为 `1331` 不足 8 位）也正确。
      仍要求文件名以**已知前缀**开头，避免给无关文件瞎安日期。
    """
    name = Path(path).name
    if not any(name.startswith(pre) for pre in _DATE_PREFIXES):
        return ""
    m = _RE_ISO.search(name)          # news_2026-09-30.jsonl
    if m:
        return f"{m.group(1)}{m.group(2)}{m.group(3)}"
    hits = _RE_D8.findall(name)
    return hits[-1] if hits else ""


# ============================================================ sidecar 读写
def fingerprint_path(p) -> Path:
    """sidecar 路径 = 产物名 + `.fingerprint`（★ 后**不带** `.json`，见 `SUFFIX` 注释）。"""
    p = Path(p)
    return p.with_name(p.name + SUFFIX)


def read_fingerprint(p) -> dict | None:
    """读 sidecar；不存在/损坏/不是 dict 一律 **None**（= 从未封存）。

    ★ 调用方用 `fp is None` 区分「从未封存」与「封存过且内容一致」——
      这两者决定的动作完全不同（前者要就地补封，后者直接放行）。
    """
    try:
        d = json.loads(fingerprint_path(p).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _write_fingerprint(p, sha1: str, label: str, *, restatements: int = 0,
                       first_written_at: str | None = None,
                       extra: dict | None = None) -> dict:
    """写 sidecar 指纹并返回记录。

    `first_written_at` 必须由调用方从**旧**指纹透传 —— 否则每次重写都会把它刷成
    今天，「这个产物第一次是什么时候落地的」就永久丢失（restatements 会失去参照）。
    """
    p = Path(p)
    fp = fingerprint_path(p)
    fp.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now().isoformat(timespec="seconds")
    rec = {"label": label, "artifact": p.name, "sha1": sha1,
           "bytes": (p.stat().st_size if p.exists() else 0),
           "written_at": now, "first_written_at": first_written_at or now,
           "restatements": int(restatements or 0)}
    if extra:
        rec["extra"] = extra
    fp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return rec


def _conflict_log_for(p) -> Path:
    """冲突记录写到哪里：**仓库内的产物 → 生产日志；仓库外的（测试临时件）→ 单独日志**。

    ★ 2026-10-06 审计修复：`scripts/selftest.py` 会在 tempfile 目录里**故意**制造
      「跨日重写 → 拒绝」「追加已封存文件 → 拒绝」「--force-refreeze 强制改写」等场景，
      而这些记录原本**无差别**写进同一个生产日志 —— 实测该文件 157 条**全是测试噪音**、
      真实生产冲突 **0 条** ⇒ 这个日志作为运维信号已完全失效（把红当常态）。
      判据用「产物是否在仓库内」：真实派生物一定在 `ROOT` 下，测试件一定在系统临时目录。
    """
    try:
        Path(p).resolve().relative_to(ROOT)
        return CONFLICT_LOG
    except (ValueError, OSError):
        return CONFLICT_LOG_TEST


def _log_conflict(p, label: str, status: str, old_sha, new_sha, note: str) -> None:
    """追加一条冲突流水（JSONL，一事件一行）—— 拒绝与强制改写都要留痕。

    `origin` 由 `_conflict_log_for()` 判定（prod / selftest），保证运维信号里
    只有真实生产事件；这是「把红当常态」的根治点。
    """
    target = _conflict_log_for(p)
    origin = "prod" if target == CONFLICT_LOG else "selftest"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "at": datetime.now().isoformat(timespec="seconds"),
            "origin": origin,
            "artifact": str(p).replace("\\", "/"), "label": label,
            "artifact_date": date_of(p), "status": status,
            "old_sha1": old_sha, "new_sha1": new_sha,
            "note": note}, ensure_ascii=False) + "\n")


def _warn(p, label, status, note) -> None:
    """往 stderr 打「已拒绝」告警（必须说清：旧内容保留 + 怎么才能强制改）。

    ★ 走 stderr 而不是 stdout：stdout 是推送正文/表格本体，混进告警会污染交付件。
    """
    print(f"[freeze] ✗ {status}：{label} → {Path(p).name}\n"
          f"         {note}\n"
          f"         旧内容<b>已保留</b>。确要改写请显式加 --force-refreeze"
          f"（或临时 QUANT_FREEZE=0）。", file=sys.stderr)


def seal(p, label: str, extra: dict | None = None) -> dict:
    """为**已存在**的产物就地补封（不修改内容）。返回 sidecar 记录。"""
    p = Path(p)
    h = sha1_of_json_file(p) if p.suffix == ".json" else sha1_of_file(p)
    if h is None:
        raise FileNotFoundError(f"产物不存在或不可读：{p}")
    return _write_fingerprint(p, h, label, extra=extra, **_carried_meta(p))


# ============================================================ 冻结写入
def _carried_meta(path) -> dict:
    """从**旧**指纹透传 `restatements` / `first_written_at`（2026-11-02 审计 P2-13）。

    ★ 为什么必须有这个函数
    ----------------------
    "关冻结"（`QUANT_FREEZE=0`）与"补封"（`--seal`）这两条路径原本直接调
    `_write_fingerprint(...)` 且**不传**这两个字段 ⇒ 取默认 0 / None，把它们刷掉。
    实测后果：28 个 bootstrap 件的 `first_written_at` 已被永久擦成当天，
    "这个产物第一次何时落地"不可再证。

    放行内容（不阻止写入）≠ 允许销毁元数据 —— 两件事必须分开。
    `_write_fingerprint` 的 docstring 也早就写明了这一点，只是调用方没遵守。
    """
    fp = read_fingerprint(path) or {}
    return {"restatements": int(fp.get("restatements") or 0),
            "first_written_at": fp.get("first_written_at")}


def frozen_write_text(path, text: str, *, label: str, artifact_date: str | None = None,
                      force: bool = False, extra: dict | None = None
                      ) -> tuple[str, dict]:
    """冻结写文本。返回 `(status, detail)`。

    status ∈ {written, same, overwritten, sealed-existing, refused}
    """
    path = Path(path)
    new_sha = sha1_text(text)
    if not enabled():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        _write_fingerprint(path, new_sha, label, extra=extra, **_carried_meta(path))
        return STATUS_WRITTEN, {"sha1": new_sha, "freeze": "disabled"}

    old_sha = sha1_of_file(path)
    fp = read_fingerprint(path)
    sealed = is_sealed(artifact_date)
    old_decl = (fp or {}).get("sha1") or old_sha

    if old_sha is not None and old_sha == new_sha:
        if fp is None:
            _write_fingerprint(path, new_sha, label, extra=extra)
            return STATUS_SAME, {"sha1": new_sha, "sealed": sealed,
                                 "fingerprint": "created"}
        return STATUS_SAME, {"sha1": new_sha, "sealed": sealed}

    if sealed and not force:
        if fp is None:
            # 产物已存在但从未封存：就地封存**旧**内容，并拒绝新内容。
            # ★ 不能反过来「先覆盖再封存」——那正好就是我们要防的静默改写。
            if old_sha is None:
                # 文件也不存在 ⇒ 该日期的产物压根没做过，没有「改写」可言
                pass
            else:
                _write_fingerprint(path, old_decl, label, extra=extra)
                _log_conflict(path, label, STATUS_SEALED_EXISTING, old_decl, new_sha,
                              "该交易日产物已存在且未封存；就地封存旧内容并拒绝改写")
                _warn(path, label, STATUS_SEALED_EXISTING,
                      f"该交易日（{artifact_date}）早于今天，且旧产物未经封存。")
                return STATUS_SEALED_EXISTING, {"old_sha1": old_decl,
                                                "new_sha1": new_sha}
        else:
            _log_conflict(path, label, STATUS_REFUSED, old_decl, new_sha,
                          "跨日重写被拒绝（内容已变化）")
            _warn(path, label, STATUS_REFUSED,
                  f"内容与已封存版本不同（已封存 {str(old_decl)[:12]}… "
                  f"≠ 本次 {new_sha[:12]}…）。")
            return STATUS_REFUSED, {"old_sha1": old_decl, "new_sha1": new_sha}

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    changed = old_sha is not None and old_sha != new_sha
    restate = int((fp or {}).get("restatements") or 0) + (1 if changed else 0)
    st = STATUS_OVERWRITTEN if changed else STATUS_WRITTEN
    if changed and sealed and force:
        _log_conflict(path, label, "forced", old_decl, new_sha,
                      "--force-refreeze 强制改写已封存产物")
    _write_fingerprint(path, new_sha, label, restatements=restate,
                       first_written_at=(fp or {}).get("first_written_at"),
                       extra=extra)
    return st, {"sha1": new_sha, "sealed": sealed, "restatements": restate}


def frozen_write_json(path, obj, *, label: str, artifact_date: str | None = None,
                      force: bool = False, indent: int = 2,
                      drop_keys=VOLATILE_KEYS, extra: dict | None = None
                      ) -> tuple[str, dict]:
    """冻结写 JSON。内容比对**剔除 `VOLATILE_KEYS`**（`generated_at` 每次都会变）。

    ★ 为什么要剔除：不剔除的话任何一次重跑都被判成「内容变了」，
      封存机制会退化成「凡重跑必拒绝」—— 既吵又掩盖真正的差异。
    """
    path = Path(path)
    new_sha = sha1_text(canonical(strip_volatile(obj, drop_keys)))
    if not enabled():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj, ensure_ascii=False, indent=indent,
                                   default=str), encoding="utf-8")
        _write_fingerprint(path, new_sha, label, extra=extra, **_carried_meta(path))
        return STATUS_WRITTEN, {"sha1": new_sha, "freeze": "disabled"}

    old_sem = sha1_of_json_file(path, drop_keys) if path.exists() else None
    fp = read_fingerprint(path)
    sealed = is_sealed(artifact_date)
    old_decl = (fp or {}).get("sha1") or old_sem

    if old_sem is not None and old_sem == new_sha:
        # 语义内容一致（只有 generated_at 之类的差异）
        if sealed:
            # ★ 即便内容一致，也必须**补封**（`old_sem` 说明旧文件是「从未封存」状态）。
            #   漏掉这一步保护就永远武装不上：每次重跑都走这条 early-return，
            #   指纹永远不会建立，文件一直裸着。实测第二次跑 ladder_20260930 时踩到。
            if fp is None:
                _write_fingerprint(path, old_sem, label, extra=extra)
                return STATUS_SAME, {"sha1": new_sha, "sealed": True,
                                     "fingerprint": "created"}
            return STATUS_SAME, {"sha1": new_sha, "sealed": True,
                                 "note": "语义内容一致；已封存不再触碰"}
        path.write_text(json.dumps(obj, ensure_ascii=False, indent=indent,
                                   default=str), encoding="utf-8")
        if fp is None:
            _write_fingerprint(path, new_sha, label, extra=extra)
        return STATUS_SAME, {"sha1": new_sha, "sealed": False,
                             "note": "语义内容一致，仅刷新易变字段"}

    if sealed and not force:
        if fp is None:
            if old_sem is not None:
                # 产物已存在但从未封存：就地封存**旧**内容，并拒绝新内容。
                # ★ 不能反过来「先覆盖再封存」——那正好就是我们要防的静默改写。
                _write_fingerprint(path, old_decl, label, extra=extra)
                _log_conflict(path, label, STATUS_SEALED_EXISTING, old_decl, new_sha,
                              "该交易日产物已存在且未封存；就地封存旧内容并拒绝改写")
                _warn(path, label, STATUS_SEALED_EXISTING,
                      f"该交易日（{artifact_date}）早于今天，且旧产物未经封存。")
                return STATUS_SEALED_EXISTING, {"old_sha1": old_decl,
                                                "new_sha1": new_sha}
            # ★ 文件压根不存在（`old_sem is None`）⇒ 该日期的产物从未生成过，
            #   不存在「改写」这回事，**必须放行**（补历史产物是合法操作）。
        else:
            _log_conflict(path, label, STATUS_REFUSED, old_decl, new_sha,
                          "跨日重写被拒绝（内容已变化）")
            _warn(path, label, STATUS_REFUSED,
                  f"内容与已封存版本不同（已封存 {str(old_decl)[:12]}… "
                  f"≠ 本次 {new_sha[:12]}…）。")
            return STATUS_REFUSED, {"old_sha1": old_decl, "new_sha1": new_sha}

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=indent,
                               default=str), encoding="utf-8")
    changed = old_sem is not None and old_sem != new_sha
    restate = int((fp or {}).get("restatements") or 0) + (1 if changed else 0)
    st = STATUS_OVERWRITTEN if changed else STATUS_WRITTEN
    if changed and sealed and force:
        _log_conflict(path, label, "forced", old_decl, new_sha,
                      "--force-refreeze 强制改写已封存产物")
    _write_fingerprint(path, new_sha, label, restatements=restate,
                       first_written_at=(fp or {}).get("first_written_at"),
                       extra=extra)
    return st, {"sha1": new_sha, "sealed": sealed, "restatements": restate}


def frozen_append_lines(path, lines: list[str], *, label: str,
                        artifact_date: str | None = None, force: bool = False,
                        extra: dict | None = None) -> tuple[str, dict]:
    """冻结追加行（JSONL 用）。

    ★ 追加型产物的「封存」语义与整体重写不同：**已封存的日期不允许再追加**。
      因为往 `news_2026-09-30.jsonl` 里补行 = 改写历史输入，
      而下游 `theme_map` 会据此重新映射题材 ⇒ 计划书随之改变。
    """
    path = Path(path)
    lines = list(lines or [])
    if not lines:
        return STATUS_SAME, {"appended": 0}
    if not enabled():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.writelines(lines)
        _write_fingerprint(path, sha1_of_file(path) or "", label, extra=extra,
                           **_carried_meta(path))
        return STATUS_WRITTEN, {"appended": len(lines), "freeze": "disabled"}

    fp = read_fingerprint(path)
    sealed = is_sealed(artifact_date)
    if sealed and not force and path.exists():
        old_sha = fp.get("sha1") if fp else sha1_of_file(path)
        _log_conflict(path, label, STATUS_REFUSED, old_sha, None,
                      f"已封存日期不允许追加 {len(lines)} 行")
        _warn(path, label, STATUS_REFUSED,
              f"该交易日（{artifact_date}）已早于今天，本次要追加 {len(lines)} 行。")
        return STATUS_REFUSED, {"appended": 0, "wanted": len(lines)}

    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    with path.open("a", encoding="utf-8") as fh:
        fh.writelines(lines)
    restate = int((fp or {}).get("restatements") or 0) + 1
    _write_fingerprint(path, sha1_of_file(path) or "", label,
                       restatements=restate,
                       first_written_at=(fp or {}).get("first_written_at"),
                       extra={"append_runs": restate, **(extra or {})})
    if sealed and force:
        _log_conflict(path, label, "forced", (fp or {}).get("sha1"), None,
                      f"--force-refreeze 强制向已封存日期追加 {len(lines)} 行")
    return (STATUS_OVERWRITTEN if existed else STATUS_WRITTEN), {
        "appended": len(lines), "sealed": sealed, "append_runs": restate}


def frozen_write_jsonl_locked(path, rows: list, *, key: str, facts: dict,
                              label: str, force: bool = False
                              ) -> tuple[str, dict]:
    """★ 分片锁定写入（2026-10-04）—— 只冻结「已经发生的事实」，放行正常推进。

    为什么需要（它和 `frozen_write_json` 不是一回事）
    -------------------------------------------------
    适用对象是 `data/live/settlement.jsonl` 这类产物：**每行一个主键**
    （`playbook_date`），行内每只票随时间 `pending → open → closed` 推进。

    · 若照 `frozen_write_json` 那样做**整文件哈希冻结** ⇒ 会把「正常推进」
      判成改写并拒绝，结算就**永远停在第一次跑的那天**；
    · 若一律放行 ⇒ 已 `closed` 的结果（真实盈亏）会被后续重跑**静默改写** ——
      而它是整个项目**唯一的实盘检验证据**（回测可以重跑，实盘不能）。

    判据（只比对 `facts`，即 `{主键值: 该行已锁定事实的 sha1}`）
    ----------------------------------------------------------
    · 新增主键                   → 放行（新的一天开始结算）
    · 已有主键、sha1 相同         → 放行（推进未触碰已锁定事实）
    · 已有主键、sha1 **不同**     → **拒绝**（已发生的事实被改动）
    · 已有主键在新内容中**消失**  → **拒绝**（记录不该被整行抹掉）

    `facts` 之外的一切（统计均值、`n_pending`、`generated_at`…）**一律放行**。
    ★ 调用方负责把「已发生的事实」投影成可哈希的 dict 并算 sha1 ——
      本函数**不猜**哪些字段算事实（那属于业务语义，不属于冻结机制）。
    """
    path = Path(path)
    text = "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows)
    new_sha = sha1_bytes(text.encode("utf-8"))

    # ★ fail-closed 自检：`facts` 的键必须是 rows 里真实存在的主键值。
    #   写错键名（例如把 `playbook_date` 写成 `date`）会让冲突检测**静默失效** ——
    #   已锁定事实改了也不会报，正是本机制最该防的失效模式 ⇒ 宁可抛异常。
    if facts:
        # ★ 支持复合主键（2026-10-23）：key 可为单字段名或字段名元组，用 `|` 拼接。
        #   超跌反弹台账主键是「date + ts_code」（同日多只票），单字段 key 会误判。
        _keys = tuple(key) if isinstance(key, (tuple, list)) else (key,)
        present = {"|".join(str(r.get(k)) for k in _keys) for r in rows}
        stray = sorted(str(k) for k in facts if str(k) not in present)
        if stray:
            raise ValueError(
                f"facts 的主键在 rows 中不存在（key={key}）：{stray}，"
                f"这会让锁定检测静默失效，拒绝写入")

    if not enabled():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        _write_fingerprint(path, new_sha, label, extra={"facts": dict(facts)},
                           **_carried_meta(path))
        return STATUS_WRITTEN, {"sha1": new_sha, "freeze": "disabled"}

    fp = read_fingerprint(path)
    old_facts = ((fp or {}).get("extra") or {}).get("facts") or {}
    # ★ `old_facts[k] != facts.get(k)` 同时覆盖「值变了」与「键消失了」两种冲突
    conflicts = sorted(k for k in old_facts if old_facts[k] != facts.get(k))

    if conflicts and not force:
        _log_conflict(path, label, STATUS_REFUSED, (fp or {}).get("sha1"), new_sha,
                      f"已锁定事实被改动：{'、'.join(conflicts)}")
        _warn(path, label, STATUS_REFUSED,
              f"已 locked 的历史事实发生变化（{len(conflicts)} 个主键："
              f"{'、'.join(conflicts)}）。已平仓结果是**历史事实**，不该被重跑改写。")
        return STATUS_REFUSED, {"conflict_keys": conflicts, "sha1": new_sha}

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    merged = {**old_facts, **facts}
    old_sha = (fp or {}).get("sha1")
    changed = old_sha is not None and old_sha != new_sha
    restate = int((fp or {}).get("restatements") or 0) + (1 if changed else 0)
    if conflicts and force:
        _log_conflict(path, label, "forced", old_sha, new_sha,
                      f"--force-refreeze 强制改写已锁定事实：{'、'.join(conflicts)}")
    _write_fingerprint(path, new_sha, label, restatements=restate,
                       first_written_at=(fp or {}).get("first_written_at"),
                       extra={"facts": merged})
    return (STATUS_OVERWRITTEN if changed else STATUS_WRITTEN), {
        "sha1": new_sha, "locked_keys": sorted(merged), "restatements": restate,
        "conflict_keys": conflicts}


# ============================================================ 体检 / CLI
def check(targets=DEFAULT_TARGETS) -> dict:
    """体检：历史产物有没有未封存的（= 随时可能被静默改写的风险点）。"""
    today = datetime.now().strftime("%Y%m%d")
    rows = []
    for pat in targets:
        for p in sorted(ROOT.glob(pat)):
            if any(m in p.name for m in SKIP_MARKERS):
                continue
            d = date_of(p)
            fp = read_fingerprint(p)
            rows.append({
                "file": str(p.relative_to(ROOT)).replace("\\", "/"),
                "artifact_date": d, "sealed": is_sealed(d, today),
                "has_fingerprint": fp is not None,
                "fingerprint_match": (
                    None if fp is None else
                    fp.get("sha1") == (sha1_of_json_file(p)
                                       if p.suffix == ".json" else sha1_of_file(p))),
                "restatements": (fp or {}).get("restatements", 0),
                "written_at": (fp or {}).get("written_at"),
            })
    risky = [r for r in rows if r["sealed"] and not r["has_fingerprint"]]
    drift = [r for r in rows if r["has_fingerprint"] and r["fingerprint_match"] is False]
    return {"today": today, "n_files": len(rows), "rows": rows,
            "unsealed": risky, "drifted": drift}


def _print_check(r: dict) -> None:
    """打印体检结果的两类风险：**已封存但无指纹**（未武装）与**指纹内容漂移**（被改过）。"""
    print(f"[freeze] 体检基准日 {r['today']}，扫描 {r['n_files']} 个产物")
    print(f"[freeze] 已封存但**无指纹**（存在被静默改写的风险）：{len(r['unsealed'])} 个")
    for x in r["unsealed"]:
        print(f"   · {x['file']}  (日期 {x['artifact_date']})")
    print(f"[freeze] 有指纹但**内容已漂移**：{len(r['drifted'])} 个")
    for x in r["drifted"]:
        print(f"   · {x['file']}  (restatements={x['restatements']}, "
              f"written_at={x['written_at']})")
    if not r["unsealed"] and not r["drifted"]:
        print("[freeze] 全部产物均已封存且内容一致。")


def main() -> int:
    """CLI：`--check` 体检 / `--conflicts N` 看流水 / `--seal` 单件补封 / `--seal-scan` 批量补封。

    无参数时等同 `--check`。只读操作（体检/看流水）永不改动产物；
    只有 `--seal*` 会写 sidecar，且**不修改产物内容**。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="派生物内容冻结 / 体检")
    ap.add_argument("--check", action="store_true", help="体检历史产物的封存状态")
    ap.add_argument("--conflicts", type=int, nargs="?", const=20, default=None,
                    help="打印最近 N 条改写冲突（默认 20）")
    ap.add_argument("--seal", default=None, help="为指定产物就地补封（不改内容）")
    ap.add_argument("--seal-scan", action="store_true",
                    help="为体检发现的**全部**「已封存但无指纹」产物补封（bootstrap）")
    ap.add_argument("--label", default="manual-seal", help="--seal 用的标签")
    args = ap.parse_args()

    if args.seal_scan:
        r = check()
        n = 0
        for x in r["unsealed"]:
            rec = seal(ROOT / x["file"], f"bootstrap-{x['artifact_date']}")
            print(f"[freeze] 已补封 {rec['artifact']}  sha1={rec['sha1'][:12]}…"
                  f"  日期 {x['artifact_date']}")
            n += 1
        print(f"[freeze] 共补封 {n} 个产物（内容未改动）。")
        if r["drifted"]:
            print(f"[freeze] ⚠ 另有 {len(r['drifted'])} 个已封存产物内容已漂移，"
                  f"请用 --conflicts 查看流水。")
        return 0

    if args.conflicts is not None:
        # ★ 生产日志只含 origin=prod 的记录（测试来源另落 CONFLICT_LOG_TEST）。
        if not CONFLICT_LOG.exists():
            print("[freeze] 无**生产**冲突记录。")
        else:
            lines = [x for x in CONFLICT_LOG.read_text(encoding="utf-8").splitlines()
                     if x.strip()]
            for ln in lines[-args.conflicts:]:
                print(ln)
        n_test = (len(CONFLICT_LOG_TEST.read_text(encoding="utf-8").splitlines())
                  if CONFLICT_LOG_TEST.exists() else 0)
        if n_test:
            print(f"[freeze] 另有 {n_test} 条**测试来源**记录（selftest 制造），"
                  f"已隔离到 {CONFLICT_LOG_TEST.name} —— 不计入运维信号。")
        return 0

    if args.seal:
        rec = seal(ROOT / args.seal if not Path(args.seal).is_absolute() else args.seal,
                   args.label)
        print(f"[freeze] 已封存 {rec['artifact']}  sha1={rec['sha1'][:12]}…")
        return 0

    _print_check(check())
    return 0


if __name__ == "__main__":
    sys.exit(main())
