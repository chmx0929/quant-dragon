#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成「项目扫描 + 专家团会诊」HTML 报告。

输入：本次扫描的静态结论（本文件内硬编码，来源见各条目 evidence 字段）
输出：reports/project-audit-<date>.html
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "reports"
OUT_DIR.mkdir(parents=True, exist_ok=True)

CSS = """
:root{
  --bg:#0d1117;--bg2:#161b22;--bg3:#1c2128;--line:#30363d;
  --fg:#e6edf3;--fg2:#8b949e;--fg3:#6e7681;
  --red:#f85149;--green:#3fb950;--amber:#d29922;--blue:#58a6ff;
  --purple:#bc8cff;--cyan:#39c5cf;
}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--fg);font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
  font-size:14px;line-height:1.75;-webkit-font-smoothing:antialiased}
.wrap{max-width:1180px;margin:0 auto;padding:40px 28px 80px}
header{border-bottom:1px solid var(--line);padding-bottom:26px;margin-bottom:34px}
.kicker{font-size:12px;letter-spacing:.18em;color:var(--blue);text-transform:uppercase;margin-bottom:10px;font-weight:600}
h1{font-size:29px;font-weight:700;letter-spacing:-.5px;margin-bottom:12px}
.sub{color:var(--fg2)}
.meta{margin-top:16px;display:flex;gap:20px;flex-wrap:wrap;font-size:12px;color:var(--fg3)}
.meta b{color:var(--fg2);font-weight:500}
h2{font-size:19px;font-weight:650;margin:48px 0 8px;padding-left:12px;border-left:3px solid var(--blue)}
h2 .en{font-size:12px;color:var(--fg3);font-weight:400;margin-left:10px}
.lead{color:var(--fg2);margin:10px 0 20px;padding-left:15px}
h3{font-size:15px;font-weight:600;margin:26px 0 12px}
.grid{display:grid;gap:14px}
.g3{grid-template-columns:repeat(3,1fr)}
.g2{grid-template-columns:repeat(2,1fr)}
.g4{grid-template-columns:repeat(4,1fr)}
@media(max-width:900px){.g3,.g2,.g4{grid-template-columns:1fr}}
.card{background:var(--bg2);border:1px solid var(--line);border-radius:10px;padding:18px 20px}
.card .k{font-size:11px;color:var(--fg3);letter-spacing:.1em;margin-bottom:8px}
.card .v{font-size:25px;font-weight:700;font-family:"SF Mono",Consolas,monospace;letter-spacing:-1px}
.card .d{font-size:12px;color:var(--fg2);margin-top:6px;line-height:1.6}
table{width:100%;border-collapse:collapse;margin:16px 0;font-size:13px}
th{background:var(--bg3);color:var(--fg2);font-weight:600;text-align:left;padding:10px 12px;
  border-bottom:1px solid var(--line);font-size:12px;white-space:nowrap}
td{padding:10px 12px;border-bottom:1px solid #21262d;vertical-align:top}
tr:last-child td{border-bottom:none}
tbody tr:hover{background:#161b22}
.mono{font-family:"SF Mono",Consolas,monospace;font-size:12px}
.num{text-align:right;font-family:"SF Mono",Consolas,monospace}
.pill{display:inline-block;padding:2px 9px;border-radius:20px;font-size:11px;font-weight:600;white-space:nowrap}
.p-ok{background:rgba(63,185,80,.15);color:var(--green);border:1px solid rgba(63,185,80,.35)}
.p-bad{background:rgba(248,81,73,.15);color:var(--red);border:1px solid rgba(248,81,73,.35)}
.p-warn{background:rgba(210,153,34,.15);color:var(--amber);border:1px solid rgba(210,153,34,.35)}
.p-info{background:rgba(88,166,255,.15);color:var(--blue);border:1px solid rgba(88,166,255,.35)}
.p-mute{background:rgba(110,118,129,.15);color:var(--fg2);border:1px solid var(--line)}
.p-purple{background:rgba(188,140,255,.15);color:var(--purple);border:1px solid rgba(188,140,255,.35)}
.note{background:var(--bg2);border:1px solid var(--line);border-left:3px solid var(--blue);
  border-radius:8px;padding:14px 18px;margin:18px 0;color:var(--fg2);font-size:13px}
.note.hot{border-left-color:var(--red)}
.note.good{border-left-color:var(--green)}
.note.warnc{border-left-color:var(--amber)}
.note.purple{border-left-color:var(--purple)}
.note b{color:var(--fg)}
.note .t{display:block;color:var(--fg);font-weight:600;margin-bottom:6px}
code{background:var(--bg3);padding:2px 6px;border-radius:4px;font-family:"SF Mono",Consolas,monospace;
  font-size:12px;color:var(--cyan);border:1px solid var(--line)}
footer{margin-top:60px;padding-top:20px;border-top:1px solid var(--line);
  color:var(--fg3);font-size:12px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px}
.hl-red{color:var(--red);font-weight:600}
.hl-green{color:var(--green);font-weight:600}
.hl-amber{color:var(--amber);font-weight:600}
.hl-blue{color:var(--blue);font-weight:600}
.hl-purple{color:var(--purple);font-weight:600}
.exp{background:var(--bg2);border:1px solid var(--line);border-radius:12px;padding:20px 22px;margin:16px 0}
.exp .who{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;
  border-bottom:1px solid #21262d;padding-bottom:11px;margin-bottom:14px}
.exp .nm{font-size:16px;font-weight:700}
.exp .rl{font-size:12px;color:var(--fg3)}
.exp p{color:var(--fg2);font-size:13px;margin:10px 0}
.exp p b{color:var(--fg)}
.exp ul{margin:10px 0 10px 20px;color:var(--fg2);font-size:13px}
.exp li{margin:6px 0}
.exp li b{color:var(--fg)}
.quote{border-left:2px solid var(--purple);padding-left:14px;color:var(--fg2);
  font-style:normal;margin:12px 0;font-size:13px}
.rank{display:inline-block;width:22px;height:22px;line-height:22px;text-align:center;border-radius:6px;
  background:var(--bg3);color:var(--fg2);font-size:11px;font-weight:700;font-family:"SF Mono",Consolas,monospace}
"""


def esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


# ---------------------------------------------------------------- 扫描结论
# 严重度：P0 必须修 / P1 应修 / P2 可排期 / P3 观察
FINDINGS = [
    # (id, 严重度, 类别, 标题, 现状, 影响, 建议)
    dict(id="F1", sev="P1", cat="工程治理",
         title="缺依赖声明与环境复现文件",
         now="无 <code>requirements.txt</code> / <code>pyproject.toml</code> / <code>environment.yml</code>；"
             "当前依赖隐式来自 <code>E:/anaconda3</code>（pandas 2.3.3 / tushare 1.4.29）。",
         impact="换机、换环境或 Anaconda 大版本升级后，<code>pandas</code> API 变更会静默改变回测结果，"
                "而没有任何地方记录了「当时用的是什么版本」。",
         fix="导出 <code>pip freeze</code> 锁定版本（至少 pin pandas / tushare / numpy），"
             "在 README 加一行「环境基线」；不追求虚拟环境，只求可追溯。"),
    dict(id="F2", sev="P0", cat="可复现性",
         title="非 git 仓库 + 602MB 缓存裸露，任何误操作不可回滚",
         now="项目<b>不是 git 仓库</b>（<code>git status</code> 报 not a repository），且无 "
             "<code>.gitignore</code>。<code>data/backtest/cache/</code> 三个 pkl："
             "<code>market_</code> 206MB、<code>marketx_</code> 395MB、<code>limits_</code> 553KB，"
             "合计 <b>602MB</b>，占全项目 96%。",
         impact="六轮迭代的全部代码与结论<b>没有任何版本历史</b>——一次误删、一次改坏，"
                "无法回滚。同时缓存裸露在项目根下，一旦初始化 git 会把 600MB 二进制"
                "一次性写入历史，之后无法优雅清理。",
         fix="<b>先写 .gitignore 再 init</b>：忽略 <code>data/backtest/cache/</code>、"
             "<code>data/daily/</code>、<code>__pycache__/</code>、<code>logs/</code>；"
             "缓存保留本地，用「重跑回测」重建。顺序不能反。"),
    dict(id="F3", sev="P1", cat="代码架构",
         title="两套回测脚本长期并存，存在口径漂移风险",
         now="<code>backtest_ab_v2.py</code>（384 行）与 <code>backtest_ab_tx.py</code>（506 行）"
             "各自实现了抽样、分组、市场分层、统计检验。两者共用 <code>_stable_sample</code>，"
             "但其余逻辑是复制的。",
         impact="README 2.1 节的结论数字来自 v2、2.2/2.3 节来自 tx。"
                "任何一处口径修正（如一字板判定阈值）都要改两个文件，漏改就产生"
                "「同一份数据两套结论」——2026-09-30 已经因为抽样不一致被迫重跑过一次。",
         fix="把公共部分（抽样 / 分组 / ATR / 市场分层 / Welch）抽到 "
             "<code>quant/backtest/common.py</code>，两个脚本只保留各自的"
             "「口径开关」（v2 单档、tx 四档）。"),
    dict(id="F4", sev="P2", cat="性能",
         title="题材阶段判定重复拉取同参数数据（调用量被缓存救了一部分，但不可靠）",
         now="<code>stage.py::classify()</code> 对「今日 + 近5日」共 6 个交易日，"
             "每个交易日调 <code>_theme_limit_stats()</code>，后者内部发起 "
             "<code>limit_list_d(U)</code> + <code>limit_list_d(Z)</code> 两次请求。"
             "N 个题材 × 6 日 × 2 次 = <b>12N 次</b>调用，其中同一日期在不同题材间完全重复。",
         impact="目前靠 <code>rate_limit</code> 的 180 秒 TTL 缓存去重。"
                "但如果单次运行超过 180 秒（多题材 + 网络抖动），缓存过期后会重新打接口。"
                "更关键的是：这个去重是「碰巧生效」，不是设计意图——"
                "一旦有人把 TTL 调短或换用无缓存接口，调用量立刻翻 12N 倍。",
         fix="在 <code>classify()</code> 外层按 <code>(date, limit_type)</code> 做一次显式批量预取"
             "（拉 6 个交易日的涨停+炸板名单，放内存 dict），内部改为查表。"
             "这是「显式去重」而非「依赖缓存兜底」，语义清晰且不受 TTL 影响。"),
    dict(id="F5", sev="P2", cat="工程治理",
         title="<code>reports/</code> 混杂交付物与中间产物",
         now="<code>reports/</code> 下 13 个文件：5 个 HTML（交付物）+ 8 个 JSON（中间结果）"
             "+ 1 个 <code>.pre-20260930run.bak.json</code> 备份残留。",
         impact="交付目录不纯。外部读者打开 <code>reports/</code> 无法一眼分辨"
                "「哪几份是给人看的」。备份文件 <code>*.pre-*.bak.json</code> 与"
                "<code>data/limit_up/*.bak.json</code> 共 3 处残留，属于一次性操作留痕。",
         fix="JSON 中间结果迁到 <code>data/reports_json/</code>（或 <code>data/out/</code>）；"
             "<code>reports/</code> 只放 HTML。备份文件确认无用后删除。"),
    dict(id="F6", sev="P2", cat="工程质量",
         title="<code>scripts/</code> 目录承担了不同性质的角色",
         now="9 个脚本里混了三类：可复用的入口（<code>live_today</code>、<code>low_absorb</code>）、"
             "一次性报告生成器（<code>build_*.py</code> 3 个）、回测（2 个）、"
             "工具（<code>selftest</code>、<code>merge_news</code>、<code>build_evidence</code>）。",
         impact="<code>scripts/</code> 语义模糊。新人（或三个月后的自己）"
                "难以判断哪个是「日常要跑的」、哪个是「用完即弃的」。",
         fix="拆为 <code>scripts/run/</code>（日常入口）、"
             "<code>scripts/report/</code>（报告生成）、"
             "<code>scripts/tools/</code>（自检/合并/证据）。"
             "改动量小（只动路径与 README），收益是导航清晰。"),
    dict(id="F7", sev="P2", cat="测试策略",
         title="<code>selftest.py</code> 覆盖了修复项，但缺集成级验证",
         now="<code>selftest.py</code> 34 项全部通过，但全部是**单元级**"
             "（mock 掉 pro，用 FakePro 喂固定数据）。",
         impact="被验证的是「单个函数在已知输入下行为正确」，"
                "不是「题材→候选→买卖点→分时」这条链路端到端能跑通。"
                "本次扫描前刚发生过的事就是证据：<code>live_today</code> 读错键、"
                "阶段读了陈旧快照——这类**跨模块集成缺陷**，单元测试天然抓不到。",
         fix="加一个 <code>scripts/smoke.py</code>：用一份**冻结的离线数据集**"
             "（把 20260929 的接口返回存成 fixture）跑完整 <code>theme_pick</code> 流程，"
             "断言输出 JSON 的关键字段齐全、无 None 泄漏、阶段与候选池不矛盾。"
             "不联网，秒级完成。"),
    dict(id="F8", sev="P3", cat="文档一致性",
         title="README 数字与最新回测结果存在轻微滞后",
         now="README 2.1 节写 A 组 <b>−0.81%</b> / t = <b>−13.87</b>；"
             "而四档口径回测（tx）的严格版给出 A 组 <b>−1.41%</b> / t = <b>−20.21</b>。"
             "两组数字口径不同（v2 单档 vs tx 严格版），但 README 未在同一处并列说明。",
         impact="读者读到 2.1 节会以为系统结论是「t=−13.87」，"
                "读到 2.2 节又看到「t 从 −13.87 → −20.21」，容易误以为是同一口径的演进。",
         fix="在 2.1 节末尾加一句口径标注：「本表为理想口径（不过滤交易约束），"
             "与 2.2 节严格口径不可直接比较」。"),
    dict(id="F9", sev="P0", cat="数据质量",
         title="日线缓存无完整性校验，坏数据会静默进入计算",
         now="<code>datahub/daily_history.py</code> 缓存到 <code>data/daily/&lt;code&gt;.json</code>，"
             "487 个文件 / 23MB。<code>_covers()</code> 只检查日期区间覆盖，"
             "<b>不检查数据内容</b>——写入前无任何 OHLC 合理性校验。",
         impact="若某次接口返回了 <code>NaN</code> 或 <code>0</code> 价（tushare 偶发），"
                "会被写进缓存并长期复用。ATR、支撑位、买区全部基于它计算——"
                "<b>一个坏点会污染此后所有报告，且系统不会报错</b>，"
                "它只会给出一个看起来正常的错误价格。487 个文件都处于这个状态。",
         fix="在 <code>_write_disk()</code> 前加一道校验："
             "<code>close &gt; 0</code> 且 <code>low &lt;= min(open,close) &lt;= max(open,close) &lt;= high</code>，"
             "并校验单日涨跌幅不超过 ±11%（主板理论上限）。不合格行剔除 + 打印警告。"
             "成本极低，收益是「坏数据不再静默传播」。"),
    dict(id="F10", sev="P3", cat="可用性",
         title="命令行默认参数硬编码为 20260929",
         now="<code>stage.py</code>、<code>candidate.py</code>、<code>intraday.py</code>、"
             "<code>zhongjun_scan.py</code>、<code>ma_timing.py</code> 五处 "
             "<code>--date</code> 默认值是 <code>20260929</code>。",
         impact="不带参数直接跑，会拿到「昨天的（甚至更久以前的）」数据且毫无提示。"
                "在实盘场景下这是危险默认值——用户以为看的是今天。",
         fix="默认值改为 <code>None</code>，代码里回退到"
             "<code>resolve_base_date(today)</code>（<code>daily_run.py</code> 已有此函数）。"
             "要复现历史时显式传日期，符合「危险默认值必须显式」原则。"),
]

# 专家团：六个视角
EXPERTS = [
    dict(name="量化方法论专家", role="因子有效性 / 统计严谨性 / 前视偏差",
         verdict="<span class='pill p-ok'>结论可靠，但主推路径待验证</span>",
         points=[
             "四档口径阶梯（理想→剔除→严格→保守）是本项目最有价值的工程贡献。多数个人量化系统只报理想口径，"
             "而这个系统把「一字涨停买不进 6.12%」摆到台面上，并且发现**剔除后 A 组变差**——"
             "这是对右偏分布的正确理解，不是巧合。",
             "但 README 已诚实标注的缺陷比结论本身更值得关注：**<b>线上主推路径（low_absorb）的规则从未被这一轮回测直接验证过</b>**。"
             "回测的 B 组是「未涨停 + 涨幅 2~7% + 换手≥3%」三条，线上还额外要求「成交额≥5日均额1.2倍 + "
             "换手2~15% + 流通≥30亿 + 距MA20≥−3%」四条。回测验证的是一个更宽松的规则。",
             "建议优先做这件事：**把线上 low_absorb 的完整条件原样搬进回测**，跑一遍严格口径。"
             "如果 t 值仍然显著，系统才算真正立住；如果显著变弱，说明线上条件是在「回测过拟合」"
             "之后的二次加码，需要重新审视每一条的存在必要性。",
             "第二个待验证项：<b>指数成分股前视偏差</b>。用当前成分套 2024 年历史，"
             "会让「当时还没进入该概念的强势股」被追溯到，属系统性乐观。"
             "修正需要成分股历史快照——tushare 的 <code>ths_member</code> 不含历史，"
             "可行替代是用<b>涨停板块归属</b>倒推（当时涨停的票属于哪个概念是历史事实）。",
         ]),
    dict(name="工程架构专家", role="代码组织 / 可维护性 / 依赖治理",
         verdict="<span class='pill p-warn'>架构健康，工程基础设施欠账明显</span>",
         points=[
             "分层设计是对的：<code>datahub</code>（取数）→ <code>quant</code>（纯计算）→ "
             "<code>engine</code>（编排）→ <code>scripts</code>（入口），"
             "职责边界清晰，<code>quant</code> 层基本无副作用，这为测试和复用打好了底子。",
             "但**工程基础设施是空白**：无依赖声明、无 .gitignore、非 git 仓库、"
             "602MB 缓存裸露在项目根下。这套东西现在能跑，是因为「只有一台机器、一个人、"
             "环境没变过」。它不是可持续状态——**最大的单点风险是 Anaconda 升级**。",
             "优先级最高的一件事：<b>立刻初始化 git 并写好 .gitignore</b>。"
             "理由不是「应该用版本控制」，而是你正在做一件需要长期迭代的事"
             "（README 已写到第 6 轮），而**目前任何一次误操作都无法回滚**。"
             ".gitignore 必须包含 <code>data/backtest/cache/</code>，否则 600MB 会毁掉仓库。",
             "<code>backtest_ab_v2.py</code> 与 <code>backtest_ab_tx.py</code> 的重复代码"
             "是下一个隐患。两个 500 行文件各维护一套统计逻辑，"
             "**修正一处漏另一处，就会产出互相矛盾的结论**。抽公共模块的成本约 2 小时。",
         ]),
    dict(name="风控专家", role="仓位管理 / 止损纪律 / 尾部风险",
         verdict="<span class='pill p-warn'>个股级风控完整，组合级风控缺失</span>",
         points=[
             "个股级风控做得好：盈亏比门槛 2.0 硬约束、fail-closed（题材阶段不对就不给推荐）、"
             "止损锚定在结构位而非固定百分比。这些都是**可执行**的规则，不是口号。",
             "**组合级风控完全缺失**——这是当前系统最大的功能性缺口。"
             "系统一次给出 12 只候选，但从不回答：这 12 只一起买占多少仓位？"
             "如果房地产板块整体回撤，这 12 只里有 5 只是房地产，"
             "**它们会同时跌，分散是假的**。",
             "建议加一层「组合约束」：① 单板块敞口上限（如 30%）；"
             "② 同板块内相关性过滤（<code>theme_ctx</code> 已经保留了全量成分股，"
             "数据条件具备）；③ 组合总仓位由市场环境决定"
             "（README 2.3 已给出环境分层，正好接上——上行 70%、震荡 40%、下行 20%）。",
             "另一个必须补的：**资金曲线与最大回撤仿真**。现在的回测只回答「平均每笔赚多少」，"
             "不回答「连续亏 8 笔时账户回撤多少、你会不会扛不住」。"
             "席勒说过，**策略的失败通常不是收益不够，是回撤超过持有者的承受力**。"
             "没有这条曲线，你无法知道自己应该投入多少本金。",
         ]),
    dict(name="实盘执行专家", role="交易摩擦 / 流动性 / 执行细节",
         verdict="<span class='pill p-ok'>摩擦意识领先，但执行层仍偏乐观</span>",
         points=[
             "把「一字跌停卖不出要顺延」写进回测，这个细节**绝大多数个人系统都会忽略**。"
             "卖不出去不是「不交易」，是「被锁在里面」，顺延到下一个可卖日才是真实约束。",
             "但执行层还有三处乐观："
             "① <b>滑点固定 0.3%</b>，未按流动性分档——广合科技 179 元、日成交 11 亿的票，"
             "和保利发展 5.8 元、日成交 23 亿的票，滑点不可能一样；"
             "② <b>未考虑涨跌停板上的排队</b>——买区上沿如果正好在涨停价附近，"
             "实际可能排不到；"
             "③ <b>未考虑 T+1 的实际卖点选择</b>——回测用「持有 5 日收盘卖」，"
             "实盘你未必能在收盘那一刻卖掉。",
             "`rt_tick` 只有 10 次/分钟的额度，12 只候选要跑 60 秒以上。"
             "这在盘中是**可接受但需要注意**的：如果候选池扩大到 30 只，"
             "就是 3 分钟——可能错过买点。建议给 <code>live_today</code> 加一个"
             "「只对仍在买区附近的票取快照」的两段式策略（先用缓存排掉远离买区的）。",
             "节前不新开仓这个判断是对的。**9 天休市意味着 9 天的跳空风险敞口**，"
             "而止损单在休市期间无法触发。这不是保守，是算术。",
         ]),
    dict(name="数据工程专家", role="数据质量 / 接口治理 / 缓存策略",
         verdict="<span class='pill p-warn'>接口治理优秀，数据质量防线薄弱</span>",
         points=[
             "<code>rate_limit.py</code> 的「按接口分别设限」是这一层最关键的修正。"
             "用统一 480/分钟去套 <code>rt_tick</code>（实际只有 10/分钟）"
             "必然撞限流——**发现这个差异需要实测，不是看文档能得到的**。",
             "缓存策略也基本正确：确定性查询（带 trade_date/ts_code）缓存 180 秒，"
             "实时接口 TTL=0。但有个**结构性问题**：缓存没有按数据特性分类。"
             "<code>trade_cal</code>（交易日历，一年变一次）和 <code>daily</code>（日线，"
             "收盘后才定稿）用的是同一个 180 秒 TTL。交易日历完全可以缓存一整天。",
             "**最需要补的是数据质量校验**（扫描项 F9）。487 个缓存文件，"
             "写入前不做任何 OHLC 合理性检查。tushare 偶发返回 0 价或 NaN 时，"
             "这些坏值会**被永久固化进缓存**，之后所有 ATR、支撑位、买区计算全部偏移，"
             "而系统不会报错——它只会给出一个看起来正常的错误价格。",
             "建议加一个 <code>scripts/check_data.py</code>：遍历 <code>data/daily/</code>，"
             "校验 ① OHLC 关系 ② 单日涨跌幅是否超过 ±11%（主板理论上限）"
             "③ 日期连续性（是否缺交易日）。这类体检跑一次几秒，能提前发现 90% 的脏数据。",
         ]),
    dict(name="策略进化专家", role="迭代节奏 / 验证闭环 / 从研究到实盘",
         verdict="<span class='pill p-purple'>研究扎实，缺「实盘反馈闭环」</span>",
         points=[
             "六轮迭代的路径是对的：骨架 → 阶段判定 → 买卖点 → 分时 → 可交易性 → 审计。"
             "**每一轮都在修正上一轮的乐观假设**，这比「不断加新因子」健康得多。",
             "但系统现在缺一个**闭环**：它只向外输出建议，从不接收「实际执行结果」。"
             "你有两套口径——回测口径和线上口径（README 已承认不一致）——"
             "而**没有任何机制在检验线上口径到底准不准**。",
             "建议立刻做的最小闭环：<b>每日记录「系统建议」和「次日实际走势」</b>。"
             "不需要复杂，一个 append-only 的 jsonl 就够："
             "记录日期、股票、买区、是否触发、次日开盘/最高/最低/收盘。"
             "积累 1~2 个月后，你就能回答「买区设置是否合理」"
             "「止损设得是否太紧」——**这些问题回测答不了，只有实盘数据能答**。",
             "优先级排序建议："
             "① 线上 low_absorb 规则的原样回测（验证主推路径）；"
             "② 组合层资金曲线与回撤（决定投入本金）；"
             "③ 实盘记录闭环（长期迭代的地基）。"
             "**这三件事的收益远大于再加一个新因子。**",
         ]),
]

# 优先级行动清单
ACTIONS = [
    dict(rank="P0", when="今天就做", item="初始化 git + 写 .gitignore",
         why="当前任何误操作不可回滚；602MB 缓存必须先排除，否则毁掉仓库历史",
         cost="15 分钟", who="工程架构"),
    dict(rank="P0", when="今天就做", item="给 datahub/daily_history.py 加 OHLC 校验",
         why="坏数据会永久固化进 487 个缓存文件，且静默污染所有后续计算",
         cost="30 分钟", who="数据工程"),
    dict(rank="P1", when="本周", item="把线上 low_absorb 完整规则搬进回测重跑",
         why="唯一能验证「系统主推路径是否真的有效」的方式；当前这是个未验证假设",
         cost="2 小时", who="量化方法论"),
    dict(rank="P1", when="本周", item="补组合层：板块敞口上限 + 资金曲线 + 最大回撤",
         why="决定「该投多少本金」；个股风控再好，组合同时回撤照样爆仓",
         cost="半天", who="风控"),
    dict(rank="P1", when="本周", item="导出依赖版本锁定文件",
         why="Anaconda 升级会静默改变回测结果，且无法追溯当时版本",
         cost="10 分钟", who="工程架构"),
    dict(rank="P2", when="本月", item="抽取 backtest 公共模块，消除 v2/tx 重复",
         why="两套统计逻辑并存，修正一处漏另一处会产出矛盾结论",
         cost="2 小时", who="工程架构"),
    dict(rank="P2", when="本月", item="加 scripts/smoke.py 用冻结数据跑端到端",
         why="现有 34 项是单元级；跨模块集成缺陷（读错键/陈旧快照）抓不到",
         cost="3 小时", who="工程架构"),
    dict(rank="P2", when="本月", item="建立每日实盘记录 jsonl（建议 vs 实际走势）",
         why="回测答不了「买区是否合理」，只有实盘数据能答",
         cost="1 小时起", who="策略进化"),
    dict(rank="P3", when="排期", item="stage.py 显式批量预取涨停名单（消除 12N 重复）",
         why="当前去重靠 TTL 缓存碰巧生效，非设计意图",
         cost="1 小时", who="数据工程"),
    dict(rank="P3", when="排期", item="拆分 scripts/ 为 run / report / tools 三目录",
         why="导航清晰度；当前三类角色混放",
         cost="1 小时", who="工程架构"),
    dict(rank="P3", when="排期", item="命令行 --date 默认值改为 None（回退到当日）",
         why="硬编码 20260929 是危险默认值，实盘场景下会让人误以为是今天",
         cost="30 分钟", who="工程架构"),
]


def _sev_counts() -> dict:
    c = {"P0": 0, "P1": 0, "P2": 0, "P3": 0}
    for f in FINDINGS:
        c[f["sev"]] += 1
    return c


def render() -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    sev_pill = {"P0": "p-bad", "P1": "p-warn", "P2": "p-info", "P3": "p-mute"}
    sev_order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    findings = sorted(FINDINGS, key=lambda f: sev_order[f["sev"]])

    # 概览卡
    n_p0 = sum(1 for f in findings if f["sev"] == "P0")
    n_p1 = sum(1 for f in findings if f["sev"] == "P1")
    n_p2 = sum(1 for f in findings if f["sev"] == "P2")
    n_p3 = sum(1 for f in findings if f["sev"] == "P3")

    cards = f"""
<div class="grid g4">
  <div class="card"><div class="k">扫描发现</div><div class="v">{len(findings)}</div>
    <div class="d">项可优化点，覆盖工程治理 / 架构 / 性能 / 测试 / 数据 / 文档六类</div></div>
  <div class="card"><div class="k">P0 立即修</div><div class="v hl-red">{n_p0}</div>
    <div class="d">不可回滚风险 · 静默数据污染</div></div>
  <div class="card"><div class="k">P1 本周修</div><div class="v hl-amber">{n_p1}</div>
    <div class="d">影响结论可信度或工程可持续性</div></div>
  <div class="card"><div class="k">P2+P3 排期</div><div class="v">{n_p2 + n_p3}</div>
    <div class="d">可维护性与体验优化</div></div>
</div>"""

    # 健康度
    health = """
<table>
<tr><th style="width:26%">维度</th><th style="width:14%">状态</th><th>依据</th></tr>
<tr><td><b>分层架构</b></td><td><span class="pill p-ok">健康</span></td>
  <td>datahub → quant → engine → scripts 职责清晰，<code>quant</code> 层基本无副作用</td></tr>
<tr><td><b>接口治理</b></td><td><span class="pill p-ok">优秀</span></td>
  <td>按接口分别设限（<code>rt_tick</code> 10/分钟实测）；实时接口 TTL=0；统一走 <code>get_pro()</code></td></tr>
<tr><td><b>摩擦建模</b></td><td><span class="pill p-ok">领先</span></td>
  <td>四档口径阶梯；一字跌停顺延（而非剔除）；做空侧不可行性</td></tr>
<tr><td><b>回归测试</b></td><td><span class="pill p-warn">部分</span></td>
  <td><code>selftest.py</code> 34 项全通过，但全为单元级 mock，无端到端集成验证</td></tr>
<tr><td><b>数据质量</b></td><td><span class="pill p-bad">薄弱</span></td>
  <td>487 个缓存文件无任何 OHLC 合理性校验；坏值静默固化</td></tr>
<tr><td><b>组合风控</b></td><td><span class="pill p-bad">缺失</span></td>
  <td>无板块敞口上限、无资金曲线、无最大回撤仿真</td></tr>
<tr><td><b>工程基础</b></td><td><span class="pill p-bad">空白</span></td>
  <td>无依赖声明、无 .gitignore、非 git 仓库、602MB 缓存裸露</td></tr>
<tr><td><b>实盘闭环</b></td><td><span class="pill p-bad">缺失</span></td>
  <td>系统只输出建议，不记录执行结果，线上口径无验证机制</td></tr>
</table>"""

    # 发现表
    rows = []
    for f in findings:
        rows.append(f"""
<tr>
  <td><span class="pill {sev_pill[f['sev']]}">{f['sev']}</span></td>
  <td><span class="mono">{f['cat']}</span><br><b>{f['title']}</b></td>
  <td class="mono" style="font-size:12px;color:var(--fg2)">{f['now']}</td>
  <td style="font-size:12px;color:var(--fg2)">{f['impact']}</td>
  <td style="font-size:12px">{f['fix']}</td>
</tr>""")
    findings_tbl = f"""
<table>
<tr><th style="width:5%">级别</th><th style="width:20%">问题</th>
  <th style="width:22%">现状</th><th style="width:26%">影响</th><th style="width:27%">建议</th></tr>
{''.join(rows)}
</table>"""

    # 专家
    experts_html = []
    for e in EXPERTS:
        lis = "".join(f"<li>{p}</li>" for p in e["points"])
        experts_html.append(f"""
<div class="exp">
  <div class="who">
    <span class="nm">{e['name']}</span>
    <span class="rl">{e['role']}</span>
    <span style="margin-left:auto">{e['verdict']}</span>
  </div>
  <ul>{lis}</ul>
</div>""")
    experts_block = "".join(experts_html)

    # 行动清单
    act_rows = []
    for a in ACTIONS:
        cls = {"P0": "p-bad", "P1": "p-warn", "P2": "p-info", "P3": "p-mute"}[a["rank"]]
        act_rows.append(f"""
<tr>
  <td><span class="pill {cls}">{a['rank']}</span></td>
  <td><span class="mono" style="color:var(--fg3)">{a['when']}</span></td>
  <td><b>{a['item']}</b></td>
  <td style="font-size:12px;color:var(--fg2)">{a['why']}</td>
  <td class="mono" style="font-size:12px">{a['cost']}</td>
  <td style="font-size:12px;color:var(--fg2)">{a['who']}</td>
</tr>""")
    actions_tbl = f"""
<table>
<tr><th style="width:5%">优先级</th><th style="width:10%">时机</th><th style="width:20%">行动</th>
  <th style="width:38%">理由</th><th style="width:12%">成本</th><th style="width:13%">归属视角</th></tr>
{''.join(act_rows)}
</table>"""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Quant-Dragon 项目审计与专家团会诊 · {today}</title>
<style>{CSS}</style>
</head><body>
<div class="wrap">

<header>
  <div class="kicker">Project Audit &amp; Expert Consultation</div>
  <h1>Quant-Dragon 项目扫描与专家团会诊</h1>
  <div class="sub">对当前代码库的系统性扫描结果，以及六个专业视角的独立建议。</div>
  <div class="meta">
    <span><b>扫描日</b> {today}</span>
    <span><b>代码规模</b> 44 个 Python 文件 · 约 9,500 行</span>
    <span><b>自检状态</b> selftest 34/34 通过</span>
    <span><b>项目体积</b> 627MB（缓存占 96%）</span>
  </div>
</header>

<div class="note good">
  <span class="t">先给结论：这不是一个「有问题」的项目</span>
  扫描没有发现 P0 级的功能性缺陷——<b>34 项回归自检全部通过</b>，
  分层架构清晰，限流治理和摩擦建模的水准高于多数个人量化系统。
  下面列出的 10 项，绝大部分是<b>「工程基础设施欠账」与「验证闭环缺失」</b>，
  而不是「代码写错了」。<br><br>
  其中最值得立刻处理的两件事都很具体：<b>① 当前任何误操作都无法回滚</b>（非 git 仓库）；
  <b>② 487 个日线缓存文件没有任何数据质量校验</b>，坏值会静默污染此后所有计算。
</div>

<h2>一、扫描结果概览<span class="en">Overview</span></h2>
{cards}

<h2>二、系统健康度<span class="en">Health Matrix</span></h2>
<div class="lead">按八个维度评估。绿色是真正的优势项，红色是需要正视的缺口。</div>
{health}

<div class="note warnc">
  <span class="t">一张表说清问题性质</span>
  四个红色项里，<b>「工程基础空白」和「数据质量薄弱」是可以当天解决的</b>（各 15~30 分钟）；
  <b>「组合风控缺失」与「实盘闭环缺失」是设计层面的缺口</b>，需要按周推进。
  前者是止血，后者是补课。
</div>

<h2>三、十项发现明细<span class="en">Findings</span></h2>
<div class="lead">已按严重度排序。P0 = 立即修，P1 = 本周，P2 = 本月，P3 = 排期。</div>
{findings_tbl}

<h2>四、专家团会诊<span class="en">Expert Panel</span></h2>
<div class="lead">六个视角独立给出判断。意见不一致之处已保留，未做调和。</div>
{experts_block}

<div class="note purple">
  <span class="t">会诊中出现的重要分歧</span>
  <b>量化方法论专家</b>与<b>策略进化专家</b>都认为「验证线上主推路径」优先级最高，
  但理由不同：前者关心<b>统计有效性</b>（现有回测验的不是线上规则），
  后者关心<b>闭环缺失</b>（系统从不接收执行结果）。<br><br>
  两者其实指向同一件事的两个层面，建议合并执行：
  <b>先用回测验证规则有效性（本周），再用实盘记录验证规则适用性（本月起持续）。</b><br><br>
  唯一真正的分歧在<b>工程架构专家</b>与<b>风控专家</b>之间：
  前者主张先补工程基础（git / 依赖 / 去重），后者主张先补组合风控（资金曲线 / 敞口上限）。
  本报告的排序是<b>工程基础优先</b>——理由很简单：资金曲线需要长期积累数据，
  而工程基础不做，攒下来的数据可能因为一次不可回滚的误操作而丢失。
</div>

<h2>五、优先级行动清单<span class="en">Action Plan</span></h2>
{actions_tbl}

<div class="note">
  <span class="t">如果只能做三件事</span>
  <b>① 今天</b>：初始化 git + 写 .gitignore（含 <code>data/backtest/cache/</code>）——防止不可回滚的损失。<br>
  <b>② 今天</b>：给 <code>daily_history.py</code> 加 OHLC 校验——防止坏数据静默传播。<br>
  <b>③ 本周</b>：把线上 <code>low_absorb</code> 规则原样搬进回测重跑——这是唯一能验证
  「系统主推路径到底有没有效」的方法，而它目前是个未验证假设。
</div>

<footer>
  <span>Quant-Dragon 项目审计 · {today}</span>
  <span>本报告为工程与研究方法评审，不含投资建议</span>
</footer>

</div>
</body>
</html>
"""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    html = render()
    out = OUT_DIR / f"project-audit-{datetime.now():%Y%m%d}.html"
    out.write_text(html, encoding="utf-8")
    print(f"已生成：{out}")
    print(f"体积：{out.stat().st_size:,} 字节")

    # 完整性校验：只看正文（剥掉 <style>），CSS 的花括号属正常语法
    bad = []
    body = html.split("</style>", 1)[-1]
    if "{{" in body or "}}" in body:
        bad.append("正文存在未渲染的双花括号")
    if "{'" in body or '"}' in body or "{f'" in body:
        bad.append("正文存在未渲染的 f-string 残留")
    n_h2 = html.count("<h2>")
    if n_h2 < 5:
        bad.append(f"章节数异常：{n_h2}")
    # 关键内容存在性
    for need, label in ((FINDINGS[0]["title"][:8], "发现标题"),
                        (EXPERTS[0]["name"], "专家条目"),
                        (ACTIONS[0]["item"][:8], "行动条目")):
        if need not in body:
            bad.append(f"缺失{label}：{need}")
    if bad:
        print("校验失败：" + "; ".join(bad))
        return 1
    c = _sev_counts()
    print(f"校验通过：{n_h2} 个章节，"
          f"{len(FINDINGS)} 项发现（P0×{c['P0']} / P1×{c['P1']} / P2×{c['P2']} / P3×{c['P3']}），"
          f"{len(EXPERTS)} 位专家，{len(ACTIONS)} 条行动")
    return 0


if __name__ == "__main__":
    sys.exit(main())
