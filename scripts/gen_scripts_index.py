#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从现行任务配置、源码引用、文档和自动化记录生成 scripts/README.md。

无参数时写索引，--check 对照当前内容，--print 预览。引用只表示用途线索。
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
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
SKIP_DIRS = {".git", "archive", ".archive", "data", "reports", "__pycache__",
             "node_modules", ".venv", "venv",
             # ★ R7-1：本项目惯例是「临时脚本 / 日志一律写 artifacts/、logs/、tmp/」，
             #   而这些目录都在 `.gitignore` 里 ⇒ 不排除它们会让「往 artifacts/ 丢一个
             #   临时 .py」直接把 `--check` 判红、跨副本还不可复现（纪律 32：假红比没红更危险）。
             "artifacts", "logs", "tmp"}
# live 只代表核心目录中存在代码引用，也可能来自研究或历史流程。
LIVE_DIRS = ("online", "engine", "quant", "config", "datahub")
# doc 包括运行指南和专题说明。变更流水和历史工作日志不作为现行使用证据。
DOC_FILES = (
    ROOT / "online" / "README.md",
    ROOT / "research" / "README.md",
    ROOT / "research" / "p01" / "README.md",
    ROOT / "research" / "concept_roles" / "README.md",
    ROOT / "AGENTS.md",
    ROOT / "README.md",
    ROOT / "docs" / "WEIBO_KOL_RADAR_V1.md",
    ROOT / "docs" / "STRATEGY_HUIMAQIANG_V1.md",
    ROOT / ".workbuddy" / "memory" / "MEMORY.md",
    ROOT / "docs" / "V7_STRATEGY.md",   # P01 归档规则（历史依据）
    ROOT / "docs" / "A21337_STRATEGY.md",
    ROOT / "docs" / "A21337_PRODUCTION.md",
    ROOT / "docs" / "A21337_VALIDATION.md",
    ROOT / "docs" / "A21337_HARNESS.md",
    ROOT / "docs" / "A21337_FEISHU.md",
    ROOT / "docs" / "STRATEGY_LIBRARY.md",
    ROOT / "docs" / "STATUS.md",        # 进度与已证伪清单
    ROOT / "docs" / "V7_PLAYBOOK.md",   # 运维手册
    ROOT / "docs" / "INDEX.md",         # 产物与入口索引
    ROOT / "docs" / "PROJECTS.md",
    ROOT / "docs" / "PIT_ARCHIVE_SOP.md",
    ROOT / "docs" / "P01_TIMING.md",
    ROOT / "research" / "subjective" / "README.md",
    ROOT / "research" / "discovery" / "README.md",
    ROOT / "docs" / "P01_KILL_SWITCH.md",
    ROOT / "docs" / "STRATEGY_HUIMAQIANG_LIVE_SOP.md",
    ROOT / "research" / "theme_intraday" / "README.md",
    ROOT / "dsh-plugin-v2" / "README.md",
)
#: 自检/冒烟
TEST_FILES = ("selftest.py", "smoke.py", "smoke_v7.py")

#: 引用识别：`\b<stem>\b`（stem 里可能含 `_`，`\b` 对 `_` 不成立 ⇒ 额外允许两侧为非标识符）
_RE_TMPL = r"(?<![A-Za-z0-9_]){stem}(?![A-Za-z0-9_])"
_RE_WORD = re.compile(r"[A-Za-z0-9_]+")
# 其他包的同名文件及类的构造器不能当作 scripts 包的依赖证据。
_RE_PACKAGE = re.compile(r"(?<![A-Za-z0-9_])scripts[./\\]__init__(?![A-Za-z0-9_])")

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

# 只列代码支持的 A21337 入口。归档调度清单不授予上线资格。
from scripts import COMMAND_PACKAGES  # noqa: E402

DAILY_PIPELINE: dict[str, str] = {
    "a21337.py": "A21337 同群限价版。run 收盘计划，push 晨核，doctor、audit 和 replay 只读，sync 核对后补表",
}


#: 写入路径探测
_RE_DATA_DIR = re.compile(r"""DATA_DIR\s*/\s*["']([^"']+)["']""")
_RE_REPORT_DIR = re.compile(r"""REPORT_DIR\s*/\s*["']([^"']+)["']""")
_RE_LITERAL = re.compile(r"""["']((?:data|reports)/[^"'\n]{0,40})["']""")


def _code_tokens(p: Path) -> set[str] | None:
    """★ 只取**代码标记**，**剔除注释与文档字符串**。

    为什么必须这么做（2026-10-04 实测）：用「整文件文本搜索」时，脚本名被
    **注释 / docstring 随口一提**就会被算成引用 —— `selftest.py` 因此被判成
    「被 `datahub/` 引用」而上到 A 档（任务或核心引用），但真实关系只是某段说明文字。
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
      可能把只在临时实验中出现的脚本判成被引用。
    """
    out = []
    for folder, dirs, files in ROOT.walk():
        dirs[:] = [name for name in dirs if name not in SKIP_DIRS]
        out.extend(folder / name for name in files if name.endswith(".py"))
    return sorted(out)


def _iter_md_files() -> list[Path]:
    """仅扫描 DOC_FILES 中存在的说明文档。"""
    return [p for p in DOC_FILES if p.is_file()]


def _automation_prompts() -> list[Path]:
    """历史自动化执行记录。当前外部任务的启停和提示词需要在应用侧核对。"""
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
    pat = _RE_PACKAGE if stem == "__init__" else _RE_TMPL.format(stem=re.escape(stem))
    return sum(len(re.findall(pat, t)) for t in toks)


def _reference_counts(toks: set[str] | None, names: set[str]) -> Counter[str]:
    """每份源码只切分一次。含连字符或非 ASCII 的脚本沿用逐名边界检查。"""
    if not toks:
        return Counter()
    counts = Counter(w for t in toks for w in _RE_WORD.findall(t) if w in names)
    for stem in names:
        if stem == "__init__" or not _RE_WORD.fullmatch(stem):
            counts[stem] = _tok_hits(toks, stem)
    return counts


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

    md_text = {p: p.read_text(encoding="utf-8", errors="replace") for p in md_files}
    auto_text = {p: p.read_text(encoding="utf-8", errors="replace") for p in autos}
    # ★ 引用判定走**代码标记**（剔注释/docstring），见 `_code_tokens` 的说明。
    scripts = sorted(SCRIPTS_DIR.glob("*.py"))
    names = {p.stem for p in scripts}
    by_file = {p: _reference_counts(_code_tokens(p), names) for p in py_files}
    rows: list[dict] = []
    for sp in scripts:
        stem = sp.stem
        # 按实际执行源码生成说明与落盘提示。兼容入口本身没有业务逻辑。
        package = COMMAND_PACKAGES.get(stem)
        target = ROOT.joinpath(*package.split("."), sp.name) if package else sp
        description = _docstring_summary(target)
        if package:
            kind = "P01 归档" if package.startswith("online.p01") else "研究"
            source = target.relative_to(ROOT).as_posix()
            description = f"[{kind}实现](../{source}) · {description}"
        rec = {"stem": stem, "file": sp.name, "summary": description,
               "writes": _writes(target), "auto": 0, "live": 0, "code": 0, "doc": 0,
               "live_by": [], "code_by": [], "doc_by": [], "auto_by": []}

        for p, counts in by_file.items():
            if p == sp:
                continue
            n = counts[stem]
            if not n:
                continue
            rel = p.relative_to(ROOT).as_posix()
            if p.relative_to(ROOT).parts[0] in LIVE_DIRS:
                rec["live"] += n
                rec["live_by"].append(rel)
            rec["code"] += n
            rec["code_by"].append(rel)

        for p, txt in md_text.items():
            n = _stem_hits(txt, stem)
            if n:
                rec["doc"] += n
                rec["doc_by"].append(p.relative_to(ROOT).as_posix())

        for p, txt in auto_text.items():
            n = _stem_hits(txt, stem)
            if n:
                rec["auto"] += n
                rec["auto_by"].append(p.parent.name[:8])

        rec["selftest"] = any(by_file.get(SCRIPTS_DIR / f, {}).get(stem, 0)
                              for f in TEST_FILES)
        for k in ("live_by", "code_by", "doc_by", "auto_by"):
            rec[k] = sorted(set(rec[k]))

        if sp.name in FORCE_TIER:
            rec["tier"] = FORCE_TIER[sp.name][0]
            rec["forced"] = FORCE_TIER[sp.name][1]
        elif sp.name in DAILY_PIPELINE:
            rec["tier"] = "A"
            rec["forced"] = f"预期调度或配套步骤：{DAILY_PIPELINE[sp.name]}"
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
    "A": ("任务或核心引用", "配置、执行记录或核心代码有引用，实际启停以平台为准"),
    "B": ("工具或文档引用", "由其他脚本、专题说明或测试引用，部分脚本用于重现历史结果"),
    "C": ("疑似孤儿", "扫描范围内未发现引用，仍须核对外部调用和复现用途"),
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
    parts.append(f"""# `scripts/` 引用索引（自动生成，请勿手改）

> 由 `scripts/gen_scripts_index.py` **机械生成**（生成日 {today}）。
> 手改会在下次生成时被覆盖；要改分类规则请改生成器。
> 校验一致性：`E:/anaconda3/python.exe scripts/gen_scripts_index.py --check`

当前选股入口为 [A21337](../docs/A21337_STRATEGY.md)。项目分为[线上系统](../online/README.md)与[策略研究](../research/README.md)。P01 已归档。分档只记录静态引用，不能证明外部任务已启用。

## 分类规则（基于证据，可解释）

引用来源按下表区分。扫描排除 `data/`、`reports/`、`archive/`、`.archive/`、`artifacts/` 等目录。P01 兼容入口的说明和落盘线索取自正式实现，落盘列为空也不能推断只读。

| 来源 | 含义 |
|:--|:--|
| `auto` | 出现在**自动化执行记录**（`.workbuddy/memory/automations/*/memory.md`），可能包含旧任务 |
| `live` | 被根目录下 `online/`、`engine/`、`quant/`、`config/` 或 `datahub/` 引用，可能包括研究和旧流程 |
| `code` | 被其他 `.py` 的**代码**引用（注释/docstring 不计，见下）⇒ 当库用 |
| `doc` | 出现在生成器 `DOC_FILES` 列出的说明或研究文档中 |

★ **引用判定走 AST 代码标记，剔除注释与文档字符串**。用「整文件文本搜索」会把
「注释里随口一提」当成依赖（实测 `selftest.py` 因此被误判成被 `datahub/` 引用）。

`__init__.py` 作为包标记固定保留。代码来源只列直接写明 scripts 包初始化文件的路径或模块名，其他包的同名文件和类构造器不计入。

`FORCE_TIER` 有人工说明时优先采用该分档。其余按表中顺序匹配。

| 档 | 名称 | 判据 | 含义 |
|:--|:--|:--|:--|
| **A** | 任务或核心引用 | 在 `DAILY_PIPELINE` 明列里 ∨ `auto` ∨ `live` | 需检查调度、历史记录与调用关系 |
| **B** | 工具或文档引用 | `code` ∨ `doc` ∨ 自检覆盖 | 检查历史复现用途 |
| **C** | 疑似孤儿 | 以上全无 | 进一步检查外部调用 |

当前入口见 [A21337 操作说明](../docs/A21337_HARNESS.md)。旧 P01 的调度清单只保留历史证据。

**统计**：共 **{len(rows)}** 个脚本 —— A 任务或核心引用 **{n_a}** / B 工具或文档引用 **{n_b}** / C 疑似孤儿 **{n_c}**。

## 已知局限（必须如实写）

- **C 档不等于可以删**。插件 JavaScript、站外调用、用户手动运行的工具和研究报告都可能用到未被 Python 引用的脚本。
- `writes` 仅按源码正则提取，动态生成的路径可能漏记。核对副作用时查看实际函数。
- Python 代码引用排除了注释和文档字符串，Markdown 文本匹配只代表提及。`doc` 只扫描 `DOC_FILES`，不含历史变更流水。
- `--check` 忽略生成日，核对脚本、引用及说明的其余内容。修改生成源后运行 `python scripts/gen_scripts_index.py`。
- `DAILY_PIPELINE` 只标注当前 A21337 命令入口，不读取或改写外部任务。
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
            pos = next((j for j, (x, y) in enumerate(zip(a, b)) if x != y),
                       min(len(a), len(b)))
            left = max(0, pos - 18)
            out.append(f"L{i + 1} 第 {pos + 1} 列 旧 {a[left:pos+42]!r} → 新 {b[left:pos+42]!r}")
            if len(out) >= limit:
                break
    return out


def check_sync(*, text: str | None = None) -> tuple[bool, str]:
    """清单是否与代码现状一致。返回 `(ok, 说明)`（不一致时**带上差异行**）。"""
    if not OUT.exists():
        return False, f"{OUT.relative_to(ROOT)} 不存在"
    if text is None:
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
        ok, note = check_sync(text=text)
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
