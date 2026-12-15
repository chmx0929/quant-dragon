"""索引已有研究脚本和历史报告。严格限定来源，只收录实验标签及数值列。"""

from __future__ import annotations

import ast
import math
import re

from .model import ROOT, Book, load_json, rel

LIBRARY = {
    "research/p01": ("p01", "P01 归因", "attr_*.py"),
    "research/rebuild": ("p01", "P01 与 V7", "*.py"),
    "research/frontier": ("p01", "V7 参数", "*.py"),
    "research/concept_roles": ("core", "概念角色 · 同成本比较", "compare.py"),
    "research/concept_roles/intraday": (
        "theme",
        "概念角色 · 分钟检验",
        "backtest*.py optimize*.py core_pool_methods.py",
    ),
    "research/theme_intraday": (
        "theme",
        "主题研究",
        "library_filter.py role_rules.py library_table.py",
    ),
    "research/concept_roles/rotation": (
        "core",
        "概念角色 · 独立选股",
        "grid.py pools.py diagnostics.py review.py",
    ),
    "research/p01/roles": (
        "p01",
        "P01 · 角色联动",
        "__main__.py study.py policy.py allocation.py explain.py",
    ),
    "research/blogger": ("blog", "微博文字", "entry_timing.py"),
    "research/huimaqiang": (
        "hmq",
        "H01 单仓",
        "huimaqiang_portfolio.py volume_band.py",
    ),
    "research/cross_platform": (
        "blog",
        "跨平台规则",
        "p01_*.py reverse_pack.py tail_yin.py weak_to_strong.py weibo_kol_portfolio.py weibo_analyze_kol.py weibo_verified_recalc*.py",
    ),
    "research/contest/bili_2026": (
        "blog",
        "B 站研究",
        "*_test.py *backtest.py strategy/*.py",
    ),
    "research/anan_distill": ("blog", "雪球规则", "backtest_anan.py"),
    "research/up_distill": ("blog", "UP 教学规则", "*.py"),
    "research/zhihu_distill": ("blog", "知乎规则", "*.py"),
    "research/discovery": (
        "discovery",
        "D01 与 D02",
        "__main__.py study.py report.py portfolio.py signals.py",
    ),
    "research/subjective": (
        "core",
        "概念角色日线与想法验证工具",
        "__main__.py corelab/__main__.py corelab/query.py",
    ),
    "research/selection_lab": ("archive", "选股实验室", "*.py"),
    "research/institutional": ("archive", "机构模型", "*.py workers/*.py"),
    "research/legacy": ("archive", "旧技术形态", "*.py"),
    "scripts": (
        "archive",
        "历史回测",
        "backtest_*.py *sweep*.py research_*.py *study*.py *grid*.py *walkforward*.py factor_*.py model_zoo.py portfolio_*.py regime_*.py optimize_*.py v7_nav.py",
    ),
    "dsh-plugin-v2/lib/lab": ("archive", "QuantBox 独立实验", "backtest_lab.py"),
    "artifacts/optimization_20261212": ("archive", "四方向补充试验", "*/*.py"),
    "artifacts/further_20261212": ("archive", "四方向追加试验", "*.py p01/*.py"),
}
DOCUMENTS = [
    ("p01", "线上系统 · P01 入口与运行边界", "online/README.md"),
    ("p01", "策略研究 · P01 改进", "research/p01/README.md"),
    ("core", "概念角色 · 日线与盘中证据", "research/concept_roles/README.md"),
    (
        "core",
        "概念角色 · 同轮兼任与独立研究",
        "research/concept_roles/rotation/README.md",
    ),
    ("p01", "P01 · 行情角色和买卖点", "research/p01/roles/README.md"),
    ("p01", "角色研究 · 复算与校验", "research/p01/roles/REPLAY.md"),
    ("archive", "策略研究 · 经验与结项依据", "research/LESSONS.md"),
    ("p01", "P01 标准时点与审计", "docs/P01_TIMING.md"),
    ("p01", "按日成分与历史影响", "docs/PIT_IMPACT_20261211.md"),
    ("p01", "规则与历史实验", "docs/STRATEGY_LIBRARY.md"),
    ("p01", "生产规则与回放差异", "docs/V7_STRATEGY.md"),
    ("hmq", "尾盘回马枪 · 历史成交", "docs/STRATEGY_HUIMAQIANG_V1.md"),
    ("theme", "盘中主题 V7 · 修正版", "research/theme_intraday/BACKTEST_V7.md"),
    ("theme", "盘中核心池与角色", "research/theme_intraday/CORE_HISTORY.md"),
    ("blog", "微博推荐台账与历史样本的区别", "docs/WEIBO_KOL_RADAR_V1.md"),
    ("blog", "知乎规则与竞价分组", "docs/ZHIHU_DISTILL_V1.md"),
    (
        "blog",
        "外部规则验证 · 尾阴、反包与市场门",
        "docs/EXTERNAL_RULES_VALIDATION_20261210.md",
    ),
    ("blog", "跨平台 · 弱转强与反包", "docs/CROSS_PLATFORM_RADAR_V1.md"),
    ("blog", "UP 教学规则", "distillation/reports/legacy/UP_DISTILL_V1.md"),
    ("blog", "标题指数研究", "distillation/reports/legacy/QL_DISTILL_V1.md"),
    ("blog", "B 站观察与首板", "research/contest/bili_2026/FINAL_RESULT.md"),
    ("blog", "B 站方法的日线近似", "research/contest/bili_2026/STRATEGY_METHOD_V1.md"),
    ("core", "核心角色 · 研究结论", "research/subjective/CORE_RESULTS.md"),
    (
        "core",
        "核心票库 · 原版交互看板",
        "artifacts/subjective/roles_20261213/dashboard.html",
    ),
    ("core", "手选信号和条件筛选", "research/subjective/README.md"),
    ("discovery", "自主研究 · 复核与选择标准", "research/discovery/README.md"),
    ("archive", "历史选股 · 胜率研究", "research/selection_lab/BEAT_WINMAX_RESULT.md"),
    ("archive", "历史选股 · 分钟入场", "research/selection_lab/MIN_ENTRY_20261130.md"),
    (
        "archive",
        "历史选股 · 轮动",
        "research/selection_lab/SECTOR_ROTATION_20261130.md",
    ),
    ("archive", "四方向优化对照", "docs/OPTIMIZATION_20261212.md"),
    ("archive", "研究约束", "docs/RESEARCH_GOVERNANCE.md"),
]
RETIRED = [
    (
        "archive",
        "已清理的旧选股、因子、标题和盘中试验",
        "research/LESSONS.md",
        "历史结论保留，退役的脚本不再作为研究入口。",
    ),
    (
        "hmq",
        "旧回马枪 · 收盘预筛或涨停价假设",
        "docs/STRATEGY_HUIMAQIANG_V1.md",
        "替代为 14:50 观察、14:51 尝试成交的 H01。",
    ),
    (
        "theme",
        "主题旧版 V1–V7",
        "research/theme_intraday/BACKTEST_V7.md",
        "旧版存在时点、复权或撮合偏差，只接入修正版。",
    ),
    (
        "blog",
        "BiliMethod 分钟结果",
        "research/contest/bili_2026/MINUTE_TEST_RESULT.md",
        "原分钟试验含未来信息，撤回。",
    ),
    (
        "blog",
        "旧标题观察股 / 旧 UP 教学 JSON",
        "research/contest/bili_2026/UP_A_TITLE_BACKTEST.md",
        "按当时资格与实际入场日重算，旧 JSON 不纳入。",
    ),
]
# 仅接受已知的研究结果目录和命名。排除新闻、行情、单条文本、博主身份及各类账户。
FILE_GROUPS = {
    "research/selection_lab": {"选股实验室": "*.json"},
    "data/backtest": {
        "组合与计划": "plangeom*.json planpf*.json main_path_grid.json main_path_oos*.json main_path_horizon_binding.json",
        "价值研究": "value*.json",
        "主题与鹊桥": "theme_*.json queqiao_study.json queqiao_intraday.json stage_gate_backtest.json",
        "执行与风险": "exec*.json capacity_curve.json feasible_gate*.json stop_stress.json overnight_entry*.json buy_zone*.json dyn_pos*.json filter_sweep*.json",
        "其他历史实验": "ab_*.json orderflow*.json news_driven*.json news_impact*.json pos_sweep_oos*.json us_filter*.json main_path_*walkforward*.json main_path_horizon_wf*.json walkforward*.json",
    },
    "artifacts": {
        "技术形态": "oversold*.json kdj*.json strategy_oversold*.json system_vs_kdj*.json intraday_*result.json buyzone*.json td9*.json weekday*.json",
        "模型与滚动": "excess_model*.json walkforward*report.json backtest_report.json portfolio_opt.json ensemble_stability.json model_zoo.json rank_top1_top3_report.json",
        "候选与仓位": "candidate_attribution*.json regime_*report.json first_limit_event*.json fixed_composite*.json *factor*report.json fillable_rank_report.json rank_ab*.json hold_grid*.json resweep*.json",
    },
    "reports": {
        "V7 参数敏感性": "v7_sweep*.json v7_robust*.json *sweep*2026*.json *validation*2026*.json walkforward*.json new_dims*.json stop_loss_*.json idle_*2026*.json kill_switch_eval.json"
    },
}
RESULT_FIELDS = (
    "n",
    "n_trades",
    "trades",
    "signals",
    "periods",
    "win",
    "win_pct",
    "wr",
    "ex_win",
    "raw_win",
    "trade_win_pct",
    "trade_win_rate_pct",
    "win_rate",
    "mean",
    "mean_pct",
    "ex_mean",
    "ret_mean",
    "trade_mean_pct",
    "mean_trade_pct",
    "cum",
    "total",
    "net",
    "net_pct",
    "total_return_pct",
    "total_pct",
    "mdd",
    "dd",
    "mdd_pct",
    "max_drawdown_pct",
    "sharpe",
    "ann",
    "ann_pct",
    "cagr_pct",
    "excess",
    "median",
    "excess_mean",
    "excess_win",
    "mean_ret",
    "ret_pct",
    "unresolved",
    "hold_days",
    "hold_mean_days",
    "max_pos",
    "per_theme",
    "hold",
    "horizon",
    "fee_pct",
    "trade_geo_pct",
)
NAME_FIELDS = (
    "label",
    "name",
    "model",
    "variant",
    "rule",
    "strategy",
    "filter",
    "scenario",
    "id",
    "seed",
    "group",
)
IGNORE = {
    "trades",
    "series",
    "records",
    "dates",
    "details",
    "curve",
    "equity_curve",
    "signals",
    "orders",
    "positions",
    "rows_raw",
    "examples",
    "names",
    "current",
    "recent",
    "picks",
    "samples",
}


def measures(value, trail=(), parent=""):
    """保留指标原名，尤其不能混淆 ex_win、raw_win、win 或把比例自行增乘 100。"""
    if len(trail) > 8:
        return
    if isinstance(value, list):
        for i, item in enumerate(value):
            if isinstance(item, (list, dict)):
                yield from measures(item, (*trail, f"#{i + 1}"), parent)
    if not isinstance(value, dict):
        return
    names = [
        str(value[k])[:110]
        for k in NAME_FIELDS
        if isinstance(value.get(k), (int, str, float))
    ]
    label = " · ".join(names) or parent
    row = {
        k: v
        for k, v in value.items()
        if k in RESULT_FIELDS and type(v) in (int, float) and math.isfinite(v)
    }
    if len(row) >= 2 and set(row).intersection(RESULT_FIELDS[5:37]):
        yield (" › ".join(trail) or "全表", label, row)
    for name, child in value.items():
        if (
            name not in IGNORE
            and isinstance(child, (dict, list))
            and len(str(name)) < 120
        ):
            yield from measures(child, (*trail, name), label)


def archive_tables(book):
    for directory, families in FILE_GROUPS.items():
        for category, patterns in families.items():
            files = sorted(
                {p for glob in patterns.split() for p in (ROOT / directory).glob(glob)}
            )
            rows, sources, keys = [], [], set()
            group = "p01" if directory == "reports" else "archive"
            for path in files:
                if re.search(
                    "live|push|pick|cookie|login|raw_|credentials|corpus|ocr", path.stem
                ):
                    continue
                try:
                    data = load_json(path)
                except (ValueError, UnicodeError) as e:
                    book.issues.append([rel(path), str(e)[:90]])
                    continue
                count = 0
                for trail, name, metrics in measures(data):
                    keys.update(metrics.keys())
                    rows.append([path.stem, name, trail, metrics])
                    sources.append(rel(path))
                    count += 1
                book.reference(
                    group,
                    "历史报告",
                    category + " · " + path.stem,
                    path,
                    f"提取 {count} 条指标行。原表为准。" if count else "仅查原报告。",
                )
                book.evidence.add(rel(path))
            if rows:
                fields = [k for k in RESULT_FIELDS if k in keys]
                book.table(
                    "source-" + str(len(book.tables)),
                    group,
                    category + " · 原表指标",
                    ["档案", "参数标签", "分组位置", *fields],
                    [
                        [p, label, trail, *[row.get(k) for k in fields]]
                        for p, label, trail, row in rows
                    ],
                    "历史报告各指标沿用原字段、单位和可用精度。ex_win 是超额胜率，不能等同交易胜率。"
                    "分段、成本及成分范围以每行来源为准。仅供查询，不合成净值。",
                    sources=sources,
                )


def add(book: Book):
    for group, name, path in DOCUMENTS:
        book.reference(group, "研究说明", name, path)
    for group, name, path, note in RETIRED:
        book.reference(group, "已撤回", name, path, note)
    for folder, (group, title, expressions) in LIBRARY.items():
        files = sorted(
            {
                path
                for pattern in expressions.split()
                for path in (ROOT / folder).glob(pattern)
            }
        )
        for file in files:
            if file.name == "__init__.py" or re.search(
                "feishu|push|live|notify|fetch|export|sync|crawler|login", file.name
            ):
                continue
            try:
                description = (
                    ast.get_docstring(ast.parse(file.read_text("utf-8-sig"))) or ""
                )
            except (UnicodeError, SyntaxError):
                description = ""
            note = description.splitlines()[0][:138] if description else ""
            if re.search(
                r"http|secret|password|token|cookie|api_key|[A-Z]:[\\/]", note, re.I
            ):
                note = ""
            book.reference(group, "代码索引", title + " · " + file.stem, file, note)
    archive_tables(book)
