#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ P2-3 `scripts/` 活性清单生成器（2026-10-04）。

回答的问题（Round 5 原文）
------------------------
「`scripts/` 里 46 个脚本没有**活性**标注。本次做冗余清理时，靠人工 grep 引用
才挡下两起误删。→ 建议加一行头部标记或建 `scripts/README.md` 清单。
**不改任何逻辑，但能让「能不能删」变成可查询的问题。**」

★ 为什么是**生成**而不是**手写**
----------------------------
手写清单一定会漂移（本项目已有先例：`FINDINGS.md §B` 里的自检项数停在 521 项，
实际已 624 项）。活性判定必须是**从代码现状机械推导**出来的，并且**可校验** ——
所以本脚本提供 `--check`：清单与代码不一致就非零退出。

分类规则（**基于证据、可解释、确定性**）
-------------------------------------
引用来源分四类，扫描时**排除** `data/`、`reports/`、`.git`、`.archive/`、`__pycache__`：

| 来源 | 含义 |
|:--|:--|
| `auto` | 出现在**定时任务提示词**（`.workbuddy/memory/automations/*/memory.md`）里 ⇒ **线上每日在跑** |
| `live` | 被 `engine/` / `quant/` / `config/` / `datahub/` 的代码引用 ⇒ **在选股链路上被复用** |
| `code` | 被其他 `.py` 引用（同目录脚本互相引用）⇒ 当库用 |
| `doc`  | 被**当前口径文档**收录（`README` / `FINDINGS` / `V7_STRATEGY` / `STATUS` / `V7_PLAYBOOK` / `INDEX` / `交易语义`）⇒ 口径/结论的产出脚本。**刻意不含 `CHANGELOG.md`**（全量流水会让此信号恒真，见「已知局限」） |

分档（优先级自上而下，命中即止）：

- **A 线上活跃** — `auto` 或 `live`。**删了线上会坏**。
- **B 工具活跃** — `code` 或 `doc` 或 被自检覆盖。**删了会丢可复现性**（回测/报告/校验口径）。
- **C 疑似孤儿** — 以上全无。**唯一「可以考虑归档」的一档**，且归档前仍须按纪律 25 全库查引用。

★ 本脚本**只读**：不移动、不归档、不删除任何文件。
★ 判定的是「有没有被引用」，**不是**「有没有用」—— B 档里大量脚本是**实证结论的唯一产出方**，
  删掉就等于把结论的依据丢了。**C 档也不等于可以删**（见 README 里「已知局限」）。

用法
----
  E:/anaconda3/python.exe scripts/gen_scripts_index.py            # 生成 scripts/README.md
  E:/anaconda3/python.exe scripts/gen_scripts_index.py --check    # 校验是否与代码一致（不一致退 3）
  E:/anaconda3/python.exe scripts/gen_scripts_index.py --print    # 只打印，不写盘
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SCRIPTS_DIR = ROOT / "scripts"
OUT = SCRIPTS_DIR / "README.md"
AUTOMATION_DIR = ROOT / ".workbuddy" / "memory" / "automations"

#: 扫描引用时跳过的目录（相对 ROOT）
SKIP_DIRS = {".git", ".archive", "data", "reports", "__pycache__",
             "node_modules", ".venv", "venv",
             # ★ R7-1：本项目惯例是「临时脚本 / 日志一律写 artifacts/、logs/、tmp/」，
             #   而这些目录都在 `.gitignore` 里 ⇒ 不排除它们会让「往 artifacts/ 丢一个
             #   临时 .py」直接把 `--check` 判红、跨副本还不可复现（纪律 32：假红比没红更危险）。
             "artifacts", "logs", "tmp"}
#: `live` 档的引用方（真正在选股链路上的代码目录）
LIVE_DIRS = ("engine", "quant", "config", "datahub")
#: 被这些文件提到算 `doc`
#:
#: ★ 2026-12-03 扩容：原来只收 `README.md` + `FINDINGS.md`，`docs/` 全不算 ⇒
#:   「当前口径权威文档里写着这个脚本该跑」和「没人提过」被归成同一档，
#:   C 档里混进了 `feishu_v7_record` / `funnel_v7` / `v7_position_add` 等**在用**脚本
#:   （实测 C 档 64 个里有 5 个是 v7 生态的）⇒ 归档时容易误删。
#:   现在补入「描述**当下状态**」的 5 份文档（策略 / 进度 / 手册 / 索引 / 术语）。
#:
#: ★★ 但**刻意排除 `docs/CHANGELOG.md`**：它是 24 万字符的全量工作流水，
#:   几乎任何跑过一次的脚本都会被它提到 ⇒ 一旦纳入，`doc` 信号退化成恒真、
#:   C 档直接归零，「疑似孤儿」这个判据就废了。实测纳入 CHANGELOG 会多命中 6 个
#:   （20 vs 14），多出来的正是「只在某天流水里出现过一次」的旧脚本。
#:   **判据**：只收「今天仍然成立」的文档，不收「历史发生过什么」的文档。
DOC_FILES = (
    ROOT / "README.md",
    ROOT / ".workbuddy" / "memory" / "FINDINGS.md",
    ROOT / "docs" / "V7_STRATEGY.md",   # 现行策略唯一权威
    ROOT / "docs" / "STATUS.md",        # 进度与已证伪清单
    ROOT / "docs" / "V7_PLAYBOOK.md",   # 运维手册
    ROOT / "docs" / "INDEX.md",         # 产物与入口索引
    ROOT / "docs" / "交易语义.md",       # 术语定义（防止口径歧义）
)
#: 自检/冒烟
TEST_FILES = ("selftest.py", "smoke.py")

#: 引用识别：`\b<stem>\b`（stem 里可能含 `_`，`\b` 对 `_` 不成立 ⇒ 额外允许两侧为非标识符）
_RE_TMPL = r"(?<![A-Za-z0-9_]){stem}(?![A-Za-z0-9_])"

#: 包标记：被 `import scripts.<x>` 依赖，不是孤儿
FORCE_TIER = {
    "__init__.py": ("A", "包标记：`import scripts.<x>` 依赖它，**不可删**"),
    "ab_ths_index.py": (
        "B",
        "同花顺题材指数匹配的 A/B 验证器（2026-10-13 修 P0「用海外指数判 A 股板块」时新增）。"
        "**需联网**、手动运行，不进每日流水线；但改 `quant/ths_concept/` 或 "
        "`quant/limit_up/ths_index.py` 后必须跑一次（等价于 `scripts/backtest_*.py` 那一档工具）"),
    "backtest_theme_source.py": (
        "B",
        "题材来源 A/B 回测（2026-10-13 新增）：比较「回测现状（同花顺概念 Top-40）」/"
        "「线上式（kpl 标签映射）」/「同花顺概念全库」三套题材池的候选与收益。"
        "**只读、离线**，产物落 `data/backtest/theme_source_ab.json`；"
        "改 `scripts/backtest_ab_tx.pick_themes` 或题材口径后应重跑"),
    "build_theme_source_report.py": (
        "B",
        "题材来源 A/B 报告构建器（读 `data/backtest/theme_source_ab.json`，数字现算、不手抄）。"
        "与 `build_audit_round3_report.py` 同档：**手动运行**，不进每日流水线"),
    "backtest_theme_geometry.py": (
        "B",
        "题材池**几何**敏感性扫描（2026-10-13 新增）：一次建宇宙 plan、再按 `theme` 字段切片，"
        "在同一窗口上跑 `count_lo × count_hi × topN` 网格，并给出边际效应与 IS/OOS 稳健性。"
        "**只读、离线**，产物落 `data/backtest/theme_geometry_ab.json`。"
        "★ 内置**可证伪性校验**：切片结果必须与「同一子集单独建 plan」逐位一致，否则退出码 1"),
    "build_theme_geometry_report.py": (
        "B",
        "题材池几何敏感性报告构建器（读 `data/backtest/theme_geometry_ab.json`，数字现算、不手抄）。"
        "与 `build_theme_source_report.py` 同档：**手动运行**，不进每日流水线"),
    "audit_label_sources.py": (
        "B",
        "★ 股票标签来源审计（2026-10-13 新增，回应「排查全部股票标签/行业/概念，"
        "统一采用同花顺题材概念标签，一股多标签」）：**只读、离线**（输入为已落盘产物，"
        "不联网、不写线上），产出 `data/backtest/label_audit.json` + "
        "`reports/label-audit-<date>.html`。盘点 5 套标签体系（kpl 题材 / Tushare 行业 / "
        "消息词典 / 同花顺指数成分 / 新增信息层）并**现算**其冲突与多标签分布。"
        "改标签口径后应重跑"),
    "backtest_theme_multilabel.py": (
        "B",
        "★ 题材**多标签** A/B 回测（2026-10-13 新增，回应「一股可以多个题材」）："
        "池 `S_single`（每股只贡献第 1 个题材名＝改动前）vs 池 `M_multi`"
        "（每股贡献全部题材名＝改动后），唯一变量是「第 2+ 题材是否进池」。"
        "**只读、离线**，产物落 `data/backtest/theme_multilabel_<s>_<e>.json`；"
        "含逐笔对照（键＝股票×进场日下标）与「只会出现在 M 的笔」的边际表现。"
        "★ 内置一致性断言：本地模拟与 `run_one` 笔数不等即退出码 4。"
        "改 `_ladder_themes` 或 kpl 题材分隔口径后应重跑"),
    "build_theme_multilabel_report.py": (
        "B",
        "题材多标签 A/B 报告构建器（读 "
        "`data/backtest/theme_multilabel_<s>_<e>.json`，数字现算、不手抄）。"
        "与 `build_theme_geometry_report.py` 同档：**手动运行**，不进每日流水线。"
        "★ 必须交代「代价（回撤变差）+ 差值未越 1 个标准误 + 两池非独立样本」"
        "（纪律 18；selftest 有对应断言）"),
}

#: ★ 每日流水线脚本（**人为明列，每条都附依据**）。
#  为什么必须明列、不能自动推导：**自动化提示词存在应用侧，仓库里只有「执行记录」**
#  （`.workbuddy/memory/automations/*/memory.md`），记录里未必逐个提到脚本名
#  ⇒ 只靠文本命中会把真在跑的脚本漏到 B 档（实测：build_playbook / settle_playbook /
#  snapshot_members / check_data 全被漏判）。明列 + 附依据是**可审计**的做法。
DAILY_PIPELINE: dict[str, str] = {
    "build_playbook.py": "每日计划书（自动化记录：交付 `reports/playbook-<date>.html`）",
    "check_data.py": "P1-1 已接入**每日自动化第二步**（上游内容合理性闸门）",
    "check_freshness.py": "出报告前的数据新鲜度门（纪律 13）",
    "daily_guard.py": "每日心跳 + 失败告警；另有**独立看门狗**自动化",
    "daily_panorama.py": ("**自动化唯一入口**（2026-11-05 起 08:05）：engine.pick 选股 → Tushare 27 接口取数 → "
                          "四硬条件结论 → 交付 `reports/panorama-<date>.html`"),
    "settle_playbook.py": "实盘结算闭环（每日推进 pending→closed）",
    "snapshot_members.py": "每日成分快照（P0-A 前视偏差的治本路径）",
    "smoke.py": "端到端冒烟（自动化记录：`smoke 33/33`）",
}

#: 写入路径探测
_RE_DATA_DIR = re.compile(r"""DATA_DIR\s*/\s*["']([^"']+)["']""")
_RE_REPORT_DIR = re.compile(r"""REPORT_DIR\s*/\s*["']([^"']+)["']""")
_RE_LITERAL = re.compile(r"""["']((?:data|reports)/[^"'\n]{0,40})["']""")


def _code_tokens(p: Path) -> set[str] | None:
    """★ 只取**代码标记**，**剔除注释与文档字符串**。

    为什么必须这么做（2026-10-04 实测）：用「整文件文本搜索」时，脚本名被
    **注释 / docstring 随口一提**就会被算成引用 —— `selftest.py` 因此被判成
    「被 `datahub/` 引用」而上到 A 档（线上活跃），但真实关系只是某段说明文字。
    ⇒ 引用判定必须是**代码级**的，否则清单会系统性地把「提过」当成「依赖」。

    token 集合 = 非 docstring 的字符串常量 ∪ Name ∪ Attribute ∪ import 名。
    （字符串常量必须保留：`importlib.spec_from_file_location("low_absorb", …)`
     与 `ROOT / "scripts" / "x.py"` 这两类真实依赖都藏在字符串里。）
    """
    try:
        tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return None
    doc_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef,
                             ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                doc_ids.add(id(body[0].value))
    toks: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in doc_ids:
                toks.add(node.value)
        elif isinstance(node, ast.Name):
            toks.add(node.id)
        elif isinstance(node, ast.Attribute):
            toks.add(node.attr)
        elif isinstance(node, ast.Import):
            for a in node.names:
                toks.add(a.name)
                toks.add(a.name.split(".")[-1])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                toks.add(node.module)
                toks.add(node.module.split(".")[-1])
            for a in node.names:
                toks.add(a.name)
    return toks


def _iter_py_files() -> list[Path]:
    """全库 `.py` 文件（跳过 `SKIP_DIRS`：data / reports / .git / .archive 等）。

    ★ `SKIP_DIRS` 漏一个目录，引用扫描就会把**数据/产物里的字符串**当成代码引用，
      档位判定会假绿（README 纪律 35 的「输入范围」那一类）。
    """
    out = []
    for p in sorted(ROOT.rglob("*.py")):
        rel = p.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        out.append(p)
    return out


def _iter_md_files() -> list[Path]:
    """全库 `.md` 文件（排除 `AUTOMATION_DIR`，自动化提示词单独按 `auto` 统计）。"""
    out = []
    for p in sorted(ROOT.rglob("*.md")):
        rel = p.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if AUTOMATION_DIR in p.parents:
            continue          # 自动化提示词单独作为 `auto` 统计
        out.append(p)
    return out


def _automation_prompts() -> list[Path]:
    """自动化执行记录（`.workbuddy/memory/automations/*/memory.md`）。

    ★ 这是「脚本是否真在线上跑」的**唯一**可在仓库内取证的材料 ——
      提示词本身存在应用侧，不在仓库里。
    """
    if not AUTOMATION_DIR.exists():
        return []
    return sorted(AUTOMATION_DIR.glob("*/memory.md"))


def _stem_hits(text: str, stem: str) -> int:
    """在 `.md` 文本里数脚本名的出现次数（文档侧口径：提到即算）。"""
    return len(re.findall(_RE_TMPL.format(stem=re.escape(stem)), text))


def _tok_hits(toks: set[str] | None, stem: str) -> int:
    """在**代码标记**里数引用次数（None ⇒ 该文件语法解析失败，按 0 计）。"""
    if not toks:
        return 0
    pat = _RE_TMPL.format(stem=re.escape(stem))
    return sum(len(re.findall(pat, t)) for t in toks)


def _docstring_summary(p: Path) -> str:
    """取模块 docstring 的**第一行**当作一句话用途。"""
    try:
        tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return "（无法解析）"
    ds = ast.get_docstring(tree) or ""
    line = next((ln.strip() for ln in ds.splitlines() if ln.strip()), "")
    line = line.lstrip("★ ").strip()
    return line or "（无 docstring）"


def _writes(p: Path) -> list[str]:
    """探测脚本落盘的目录（粗粒度、只作提示）。"""
    try:
        txt = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out: set[str] = set()
    for m in _RE_DATA_DIR.finditer(txt):
        out.add(f"data/{m.group(1)}")
    for m in _RE_REPORT_DIR.finditer(txt):
        out.add(f"reports/{m.group(1)}")
    for m in _RE_LITERAL.finditer(txt):
        lit = m.group(1)
        # 只要目录形态（以 / 结尾或没有扩展名），避免把文件名当目录
        head = lit.split("/")[0]
        tail = lit[len(head) + 1:]
        if tail and "." in tail.split("/")[-1]:
            continue
        out.add(lit if tail.endswith("/") else lit + "/")
    return sorted(out)[:6]


def gather() -> list[dict]:
    """扫描全库引用情况 → 每个脚本一条记录（确定性排序）。"""
    py_files = _iter_py_files()
    md_files = _iter_md_files()
    autos = _automation_prompts()

    py_text = {p: p.read_text(encoding="utf-8", errors="replace") for p in py_files}
    md_text = {p: p.read_text(encoding="utf-8", errors="replace") for p in md_files}
    auto_text = {p: p.read_text(encoding="utf-8", errors="replace") for p in autos}
    # ★ 引用判定走**代码标记**（剔注释/docstring），见 `_code_tokens` 的说明。
    py_toks = {p: _code_tokens(p) for p in py_files}
    del py_text

    scripts = sorted(SCRIPTS_DIR.glob("*.py"))
    rows: list[dict] = []
    for sp in scripts:
        stem = sp.stem
        rec = {"stem": stem, "file": sp.name, "summary": _docstring_summary(sp),
               "writes": _writes(sp), "auto": 0, "live": 0, "code": 0, "doc": 0,
               "live_by": [], "code_by": [], "doc_by": [], "auto_by": []}

        for p, toks in py_toks.items():
            if p == sp:
                continue
            n = _tok_hits(toks, stem)
            if not n:
                continue
            rel = p.relative_to(ROOT).as_posix()
            if p.parent.name in LIVE_DIRS or p.parent.parent.name in LIVE_DIRS:
                rec["live"] += n
                rec["live_by"].append(rel)
            rec["code"] += n
            rec["code_by"].append(rel)

        for p, txt in md_text.items():
            if p in DOC_FILES:
                n = _stem_hits(txt, stem)
                if n:
                    rec["doc"] += n
                    rec["doc_by"].append(p.relative_to(ROOT).as_posix())

        for p, txt in auto_text.items():
            n = _stem_hits(txt, stem)
            if n:
                rec["auto"] += n
                rec["auto_by"].append(p.parent.name[:8])

        rec["selftest"] = any(_tok_hits(py_toks.get(SCRIPTS_DIR / f), stem)
                              for f in TEST_FILES)
        for k in ("live_by", "code_by", "doc_by", "auto_by"):
            rec[k] = sorted(set(rec[k]))

        if sp.name in FORCE_TIER:
            rec["tier"] = FORCE_TIER[sp.name][0]
            rec["forced"] = FORCE_TIER[sp.name][1]
        elif sp.name in DAILY_PIPELINE:
            rec["tier"] = "A"
            rec["forced"] = f"每日流水线：{DAILY_PIPELINE[sp.name]}"
        elif rec["auto"] or rec["live"]:
            rec["tier"] = "A"
        elif rec["code"] or rec["doc"] or rec["selftest"]:
            rec["tier"] = "B"
        else:
            rec["tier"] = "C"
        rows.append(rec)
    rows.sort(key=lambda r: (r["tier"], r["stem"]))
    return rows


TIER_DOC = {
    "A": ("线上活跃", "每日流水线明列 / 执行记录提及 / 选股链路代码引用 —— **删了线上会坏**"),
    "B": ("工具活跃", "被脚本互引 / 当前口径文档收录 / 自检覆盖 —— **删了丢可复现性**"),
    "C": ("疑似孤儿", "全库无引用 —— **唯一「可考虑归档」的一档**，归档前仍须查引用"),
}


def render(rows: list[dict]) -> str:
    """把分类结果渲染成 `scripts/README.md` 全文。

    ★ 清单**不含任何时间戳之外的运行态字段**（刻意）：它必须是「代码结构 + 文档收录」
      的纯函数，`--check` 才能逐字节比对。
    """
    n_a = sum(1 for r in rows if r["tier"] == "A")
    n_b = sum(1 for r in rows if r["tier"] == "B")
    n_c = sum(1 for r in rows if r["tier"] == "C")
    today = datetime.now().strftime("%Y-%m-%d")
    parts: list[str] = []
    parts.append(f"""# `scripts/` 活性清单（自动生成，请勿手改）

> 由 `scripts/gen_scripts_index.py` **机械生成**（生成日 {today}）。
> 手改会在下次生成时被覆盖；要改分类规则请改生成器。
> 校验一致性：`E:/anaconda3/python.exe scripts/gen_scripts_index.py --check`

**回答的问题（Round 5 P2-3）**：`scripts/` 里每个脚本「能不能删」。
本次冗余清理时靠人工 grep 引用才挡下两起误删 ⇒ 把它变成**可查询**的问题。

## 分类规则（基于证据，可解释）

引用来源四类（扫描时排除 `data/`、`reports/`、`.git`、`.archive/`、`__pycache__`）：

| 来源 | 含义 |
|:--|:--|
| `auto` | 出现在**自动化执行记录**（`.workbuddy/memory/automations/*/memory.md`）⇒ 线上在跑 |
| `live` | 被 `engine/` / `quant/` / `config/` / `datahub/` 的**代码**引用 ⇒ 在选股链路上被复用 |
| `code` | 被其他 `.py` 的**代码**引用（注释/docstring 不计，见下）⇒ 当库用 |
| `doc` | 被 `README.md` / `FINDINGS.md` 收录 ⇒ 口径或结论的产出脚本 |

★ **引用判定走 AST 代码标记，剔除注释与文档字符串**。用「整文件文本搜索」会把
「注释里随口一提」当成依赖（实测 `selftest.py` 因此被误判成被 `datahub/` 引用）。

分档（优先级自上而下，命中即止）：

| 档 | 名称 | 判据 | 含义 |
|:--|:--|:--|:--|
| **A** | 线上活跃 | 在 `DAILY_PIPELINE` 明列里 ∨ `auto` ∨ `live` | 删了**线上会坏** |
| **B** | 工具活跃 | `code` ∨ `doc` ∨ 自检覆盖 | 删了**丢可复现性** |
| **C** | 疑似孤儿 | 以上全无 | 唯一「可考虑归档」的一档 |

`DAILY_PIPELINE` 是**人为明列的每日流水线脚本**（每条在表里附**依据**）。必须明列的原因是：
**自动化提示词存在应用侧，仓库里只有执行记录**，记录未必逐个提到脚本名 ——
只靠文本命中会把真在跑的脚本漏判到 B 档（实测 `build_playbook` / `settle_playbook` /
`snapshot_members` / `check_data` 全被漏判）。

**统计**：共 **{len(rows)}** 个脚本 —— A 线上活跃 **{n_a}** / B 工具活跃 **{n_b}** / C 疑似孤儿 **{n_c}**。

## 已知局限（必须如实写）

- 判的是「**有没有被引用**」，不是「有没有用」。B 档里大量脚本是**实证结论的唯一产出方**
  （如 `overfit_test.py` 的 PBO/DSR、`member_audit.py` 的前视偏差量化），
  删掉就等于把结论的依据丢了。
- **C 档不等于可以删**：本清单是**必要证据**，不是充分证据。归档前仍须按纪律 25
  「删除已入库产物前必查引用」全库复查，并确认没有外部（自动化提示词之外的）使用者。
- `writes` 是从源码里**粗粒度**正则抽取的目录提示，可能漏（尤其是动态拼路径）。
- **清单不含任何时间戳**（刻意）：它是「代码结构 + 文档收录」的**纯函数** ⇒ 才能用
  `--check` 做一致性校验。**若改了任何脚本、或新增/删除脚本引用，必须重跑生成器**，
  否则自检会失败。
- **只展示「有没有引用」，不展示引用计数**（刻意）：计数会随任何文档/脚本编辑而变动，
  清单会被文档 churn 拖着抖、自检天天报不一致，最后只能被迫放宽校验。
  只报「有无」时，清单只在**引用关系出现/消失**时变化 —— 那才是有意义的信号。
- `.py` 侧只数**代码标记**（剔注释/docstring），`.md` 侧是文本命中（文档里提到即算），
  两侧口径不同 ⇒ 表中 `doc` 一列**只说明「文档提过」**，不等于被引用。
- **`doc` 只认「当前口径文档」**（`README` / `FINDINGS` / `V7_STRATEGY` / `STATUS` /
  `V7_PLAYBOOK` / `INDEX` / `交易语义`），**刻意不含 `docs/CHANGELOG.md`**：
  CHANGELOG 是全量工作流水，几乎任何跑过一两次的脚本都会被它提到 ⇒ 纳入后
  `doc` 恒真、C 档归零，「疑似孤儿」判据作废。**只收「今天仍成立」的文档，
  不收「历史发生过什么」的文档。** 要归档某个脚本前，仍应单独 grep 一遍 CHANGELOG
  确认它的历史结论有没有被别人依赖。
- `DAILY_PIPELINE` 是**人为维护**的清单：它无法自动推导（提示词在应用侧）。
  若每日流水线增删了脚本，必须同步改生成器 —— 否则 A 档会失真。
- 分类结果依赖目录结构约定（`LIVE_DIRS` / `DOC_FILES` / `AUTOMATION_DIR`），约定变了要同步改生成器。

---
""")

    for tier in ("A", "B", "C"):
        sub = [r for r in rows if r["tier"] == tier]
        name, desc = TIER_DOC[tier]
        parts.append(f"\n## {tier} 档 · {name}（{len(sub)} 个）\n\n{desc}\n")
        if not sub:
            parts.append("\n_（空）_\n")
            continue
        parts.append("\n| 脚本 | 一句话用途 | 引用来源 | 落盘 | 自检 |\n")
        parts.append("|:--|:--|:--|:--|:--|\n")
        for r in sub:
            # ★ 只展示「有没有」这类引用，**不展示计数**（2026-10-04 实测教训）：
            #   计数会随**任何文档/脚本编辑**而变动 ⇒ 清单被文档 churn 拖着抖，
            #   自检天天报「不一致」，最后只能被迫放宽校验、清单重新变成摆设。
            #   只报「有无」时，清单只在**引用关系出现/消失**时变化 —— 那才是有意义的信号。
            refs = [k for k in ("auto", "live", "code", "doc") if r[k]]
            refs_s = "、".join(refs) or "—"
            if r.get("forced"):
                refs_s = f'<b>强制</b>：{r["forced"]}'
            who = (r["auto_by"] + r["live_by"])[:3] or r["code_by"][:2] or ["—"]
            writes = "、".join(r["writes"]) or "—"
            parts.append(
                f"| `{r['file']}` | {r['summary']} | {refs_s}<br>"
                f"<sub>{'、'.join(who)}</sub> | {writes} | "
                f"{'✓' if r['selftest'] else ''} |\n")
    return "".join(parts)


def rendered() -> tuple[str, list[dict]]:
    """生成清单正文 + 记录（供 `main` 与自检共用，避免两处逻辑漂移）。"""
    rows = gather()
    return render(rows), rows


def _norm(s: str) -> str:
    """抹掉「生成日」后比较 —— 否则每天 `--check` 都会报不一致。"""
    return re.sub(r"（生成日 \d{4}-\d{2}-\d{2}）", "（生成日 X）", s)


def _diff_lines(old: str, new: str, limit: int = 3) -> list[str]:
    """列出清单差异的前几行（已抹掉生成日）。

    ★ 为什么需要它（2026-10-14）：原来只报「不一致」，无法区分两种情况 ——
      ① 代码真的增删了脚本（需要人介入）；② `FINDINGS.md` 归档里新增了一句对某脚本的提及
      （记忆压缩的副产物，**预期内**、重跑一次生成器即可）。
      报出差异行后一眼可判。（纪律 32：假红比没红更危险 ⇒ 办法是让「红」有信息量。）
    """
    o, n = _norm(old).splitlines(), _norm(new).splitlines()
    out: list[str] = []
    for i in range(max(len(o), len(n))):
        a = o[i] if i < len(o) else ""
        b = n[i] if i < len(n) else ""
        if a != b:
            out.append(f"L{i + 1} 旧 {a[:56]!r} → 新 {b[:56]!r}")
            if len(out) >= limit:
                break
    return out


def check_sync() -> tuple[bool, str]:
    """清单是否与代码现状一致。返回 `(ok, 说明)`（不一致时**带上差异行**）。"""
    if not OUT.exists():
        return False, f"{OUT.relative_to(ROOT)} 不存在"
    text, _ = rendered()
    old = OUT.read_text(encoding="utf-8")
    if _norm(old) == _norm(text):
        return True, "清单与代码一致"
    d = _diff_lines(old, text)
    tail = f"；差异 {len(d)} 处：{' ｜ '.join(d)}" if d else ""
    return False, f"{OUT.relative_to(ROOT)} 与代码不一致{tail}"


def main() -> int:
    """CLI：生成或校验 `scripts/README.md`。

    `--check` 只校验，不一致退出码 3（已接入 `daily_guard` 判据 E）；
    `--print` 只打印不写盘。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="scripts/ 活性清单生成 / 校验")
    ap.add_argument("--check", action="store_true",
                    help="只校验：清单与代码现状不一致则退出码 3")
    ap.add_argument("--print", dest="do_print", action="store_true",
                    help="只打印，不写盘")
    args = ap.parse_args()

    text, rows = rendered()
    n_a = sum(1 for r in rows if r["tier"] == "A")
    n_b = sum(1 for r in rows if r["tier"] == "B")
    n_c = sum(1 for r in rows if r["tier"] == "C")
    print(f"[scripts-index] {len(rows)} 个脚本：A {n_a} / B {n_b} / C {n_c}",
          file=sys.stderr)
    for r in rows:
        if r["tier"] == "C":
            print(f"[scripts-index]   C 疑似孤儿：{r['file']}", file=sys.stderr)

    if args.do_print:
        print(text)
        return 0

    if args.check:
        ok, note = check_sync()
        if not ok:
            print(f"[scripts-index] ✗ {note} —— 请重跑 "
                  f"`scripts/gen_scripts_index.py`", file=sys.stderr)
            return 3
        print(f"[scripts-index] ✓ {note}", file=sys.stderr)
        return 0

    OUT.write_text(text, encoding="utf-8")
    print(f"[scripts-index] → {OUT.relative_to(ROOT)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
