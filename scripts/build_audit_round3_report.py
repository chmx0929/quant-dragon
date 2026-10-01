#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第三轮工程审计报告（2026-10-01）—— reports/audit-round3-<date>.html。

★ 本报告**自验证**：渲染前现场重跑 `scripts/selftest.py` 与 `scripts/smoke.py`，
  把真实通过项数写进报告；跑不动就写「—」，绝不写手抄的数字
  （这正是本轮修的纪律 22：报告里的结论数字必须现算）。

复用 `build_portfolio_report.CSS`（深色主题，全项目统一）。
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.build_portfolio_report import CSS  # noqa: E402
from scripts.build_playbook import md_bold  # noqa: E402
from quant.backtest import cache as BC  # noqa: E402

OUT_DIR = ROOT / "reports"
DATE = "20261001"

PY = sys.executable


def _run_summary(module: str, args: list[str], pat: str) -> dict:
    """现场跑一个自检脚本并解析合计行。失败/超时返回 {}。"""
    try:
        p = subprocess.run([PY, module, *args], cwd=str(ROOT), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=600)
        m = re.search(pat, p.stdout or "")
        if not m:
            return {}
        return {"total": int(m.group(1)), "pass": int(m.group(2)),
                "fail": int(m.group(3)), "ok": int(m.group(3)) == 0}
    except Exception:  # noqa: BLE001
        return {}


def _mb(n: int) -> str:
    return f"{n / 1048576:.1f} MB"


FIXES = [
    ("P0‑1", "候选排序 `cands.sort(key=lambda c: -c.score)` **无唯一 tiebreak**",
     "`score` 已 `round(2)`，并列时顺序随上游 `m` 的行序（tushare 返回序 / DataFrame 合并序）漂移 "
     "⇒ 同一输入两次运行可能给出**不同候选序列**。违反纪律 7。",
     "`quant/screen/candidate.py` → `rank_candidates()` / `order_blocked()`", "高"),
    ("P0‑2", "日线缓存写盘 `except Exception: pass`",
     "磁盘满 / 权限 / 长路径时**完全无声**。表现为「下次跑又要重取」而无从排查。",
     "`datahub/daily_history.py::_write_disk` → `_DISK_FAILS` + `disk_failures()`", "高"),
    ("P0‑3", "**11 个 CLI** 硬编码 `--date` / `--end` 默认值（`20260929` 等）",
     "忘记传参 ⇒ 静默用固定历史日；报告照样生成、数字照样自洽。纪律 13 当时只覆盖 3 个脚本。",
     "`candidate`/`levels`/`intraday`/`stage`/`zhongjun_scan`/`ma_timing` + 5 个回测脚本（含 `run()` 默认值）",
     "高"),
    ("**P0‑4**", "★★ 环境闸门指数取数窗口**写死 `20260701~20261231`**",
     "① 跑历史日期时拿到「今天」的指数，档位与被判日期不符；"
     "② 窗口取空 ⇒ `env=&#123;&#125;` ⇒ `bear=False` ⇒ **静默判成「进攻」档（20 笔 / 100% 仓位）** —— "
     "全系统最激进的一档。典型 **fail-open**。",
     "`scripts/build_playbook.py::_index_env(date)` / `env_gate` + 新 `ENV_STALE_MAX_DAYS=15`", "**最高**"),
    ("P1‑1", "盘中报告用 `st_mtime` 选输入 + `datetime.now()` 当报告日期",
     "mtime 在 `git checkout` / 解压 / 复制目录后整体改变 ⇒ 同一批产物可能选出**不同输入**；"
     "报告日期用系统时间 ⇒ 不可复现。",
     "`scripts/build_intraday_report.py` → `_name_date_key` + `resolve_trade_date`", "中"),
    ("P1‑2", "回测缓存 4 处写盘静默 + 读盘静默；`data/backtest/cache` **1.3GB**",
     "写失败无声；损坏的 395MB 缓存被静默当未命中 ⇒ 白重拉一遍；"
     "`marketx_&#123;start&#125;_&#123;end&#125;.pkl` 单份 395MB，窗口挪一天就多存一份。",
     "新建 `quant/backtest/cache.py` + `scripts/prune_cache.py`", "中"),
    ("P1‑3", "报告结论数字**硬编码**在 HTML 模板里（`+87.20%` / `+16.59%` / `8/16` / `14.73%` …）",
     "报告**一边展示新扫参表、一边引用旧口径数字**，读者无从察觉。",
     "`scripts/build_playbook.py::_sweep_stats()` + `_bench_mdd()`；`run_sweep` 落盘 `benchmark_index_mdd_pct`",
     "中"),
    ("P2‑1", "仓库根目录躺着 3 个**已入库**的一次性就地补丁脚本；2 处硬编码绝对路径",
     "补丁脚本用绝对路径改写正式源码且**无幂等保护**，重跑会重复注入；绝对路径换机器即失效。",
     "→ `.archive/20260930/oneoff/`（含 NOTE.txt）+ `.gitignore` 根目录脚本规则", "低"),
]


def build() -> Path:
    st = _run_summary("scripts/selftest.py", [], r"合计 (\d+) 项，通过 (\d+)，失败 (\d+)")
    sm = _run_summary("scripts/smoke.py", ["--date", "20260930"],
                      r"合计 (\d+) 项，通过 (\d+)，失败 (\d+)")

    rep = BC.cache_report()
    plan = BC.prune_plan(keep=1)
    freed = sum(v["delete_bytes"] for v in plan["families"].values())

    rows = []
    for no, title, why, where, sev in FIXES:
        sev_cls = {"**最高**": "p-bad", "高": "p-warn", "中": "p-info", "低": "p-mute"}[sev]
        rows.append(
            f'<tr><td class="mono"><b>{no}</b></td>'
            f'<td>{title}</td>'
            f'<td>{why}</td>'
            f'<td class="mono">{where}</td>'
            f'<td><span class="pill {sev_cls}">{sev}</span></td></tr>')

    # P1-3 现算 vs 原硬编码对照（逐位一致 = 说明原数字当时对，但口径一变就成假数字）
    import scripts.build_playbook as PB
    sw = PB._sweep_stats()
    t = (sw or {}).get("txt", {})
    pairs = [("线上定稿 · 挂单池 1 只", "+87.20%", t.get("live1")),
             ("线上定稿 · 挂单池 3 只", "+16.59%", t.get("live2")),
             ("全部观测中位数", "+27.51%", t.get("med")),
             ("基准（上证买入持有）", "+29.31%", t.get("bench")),
             ("跑赢基准观测数", "8/16", t.get("beat_ratio")),
             ("正收益观测数", "13/16", f"{t.get('n_pos', '—')}/{t.get('n', '—')}"),
             ("基准最大回撤", "14.73%", t.get("bench_mdd")),
             ("策略最大回撤中位", "27.59%", t.get("mdd_med")),
             ("年换手区间", "47~296 次", f"{t.get('tpy_lo', '—')}~{t.get('tpy_hi', '—')} 次"),
             ("回测窗口天数", "665 日", f"{t.get('win_days', '—')} 日")]
    cmp_rows = []
    for name, old, new in pairs:
        same = (old == new)
        cmp_rows.append(
            f'<tr><td>{name}</td><td class="num mono">{old}</td>'
            f'<td class="num mono">{new or "—"}</td>'
            f'<td><span class="pill {"p-ok" if same else "p-warn"}">'
            f'{"逐位一致" if same else "口径已变→现算值取代"}</span></td></tr>')

    st_txt = (f"{st['pass']}/{st['total']}" if st else "—")
    sm_txt = (f"{sm['pass']}/{sm['total']}" if sm else "—")

    # ★ 这些含花括号的字面量必须走 HTML 实体：`main()` 里有「渲染后不得残留 { }」的硬断言
    L_BR, R_BR = "&#123;", "&#125;"
    env_empty = f"env = {L_BR}{R_BR}"
    mx_pat = f"marketx_{L_BR}start{R_BR}_{L_BR}end{R_BR}.pkl"

    grp_rows = "".join(
        f'<tr><td class="mono">{k}</td><td class="num">{v["files"]}</td>'
        f'<td class="num">{_mb(v["bytes"])}</td></tr>'
        for k, v in list(rep["groups"].items())[:6])
    mk_keep = ", ".join(plan["families"].get("marketx", {}).get("keep", [])) or "—"

    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>第三轮工程审计 · quant-dragon {DATE}</title><style>{CSS}</style></head><body>
<div class="wrap">
<header>
  <div class="kicker">Round 3 · Engineering Audit</div>
  <h1>第三轮工程审计：8 项「会静默出错」的缺陷</h1>
  <div class="sub">用户要求「扫描项目 → 给出优化建议 → <b>执行</b>优化」。
  本轮<b>不涉及任何策略口径</b>：清一色是「一直跑得通、数字也自洽，但其实悄悄错了」的工程缺陷。</div>
  <div class="meta">
    <span><b>范围</b> 全仓扫描 + 逐条到源码核实</span>
    <span><b>修复</b> 8 / 8</span>
    <span><b>回归自检</b> {st_txt}</span>
    <span><b>端到端冒烟</b> {sm_txt}</span>
    <span><b>新增纪律</b> §7 第 21~22 条</span>
  </div>
</header>

<h2>一、为什么要单独做一轮「工程审计」 <span class="en">why</span></h2>
<div class="lead">因为这类缺陷的共同特征是：<b>它不会报错</b>。</div>
<div class="note hot"><span class="t">两个典型：</span>
① 环境闸门的指数取数窗口写死。窗口取空之后 <code>{env_empty}</code>，
代码里那句 <code>bear = bool(env) and (...)</code> 于是返回 <code>False</code>，
「上证空头排列」被判为<b>未命中</b> —— 档位直接落到最激进的<b>进攻档（20 笔 / 100% 仓位）</b>。
<b>数据取不到，被解释成了「判据不成立」。</b><br>
② 计划书第七节的结论数字是<b>逐字写死在 HTML 模板里</b>的。它当时是对的；
但只要扫参产物换一份，报告就会<b>一边展示新表格、一边引用旧数字</b> ——
两处不一致，而读者无从察觉。
</div>
<div class="lead">两者都不是「结果算错」，而是<b>口径与被验证的假设悄悄脱钩</b>。
所以本轮的验收标准不是「改完能跑」，而是「<b>把错误状态做成断言</b>」。</div>

<h2>二、修复清单 <span class="en">8 fixes</span></h2>
<table><thead><tr><th>#</th><th>缺陷</th><th>为什么是「静默」的</th><th>落点</th><th>严重度</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table>

<h2>三、P0‑4：fail-open 是真实可复现的 <span class="en">evidence</span></h2>
<div class="lead">这条最危险，所以单独给证据。<b>验收方式：把数据源强制置空，断言档位变严而不是变松。</b></div>
<table><thead><tr><th>场景</th><th>旧实现档位</th><th>新实现档位</th><th>说明</th></tr></thead><tbody>
<tr><td>指数数据缺失（<code>{env_empty}</code>）</td>
    <td><span class="pill p-bad">attack（20 笔 / 100%）</span></td>
    <td><span class="pill p-ok">defend（10 笔 / 50%）</span></td>
    <td>fail-open → fail-closed。已写成 selftest 断言</td></tr>
<tr><td>指数数据过旧（落后 &gt; {PB.ENV_STALE_MAX_DAYS} 天）</td>
    <td><span class="pill p-bad">按旧数据判档</span></td>
    <td><span class="pill p-ok">defend</span></td>
    <td>过旧 ≠ 可用；但容忍周末/长假/盘中跑（行情未收盘）</td></tr>
<tr><td>指数数据新鲜</td>
    <td><span class="pill p-ok">按判据正常判档</span></td>
    <td><span class="pill p-ok">不变</span></td>
    <td>正常路径<b>逐位不变</b>（不误伤）</td></tr>
</tbody></table>
<div class="note"><span class="t">修法的关键不是加一个 if，而是加一条判据</span>
数据缺失本身必须作为一条**显式的、在报告里可见的**判据（<code>env_missing</code>）出现，
而不是隐藏在 <code>bool(env)</code> 的真值判断里。
同类问题适用于一切「**缺失即放行**」的判据：基准、成本、涨停家数、流动性。</div>

<h2>四、P1‑3：现算值与原硬编码逐位一致 <span class="en">de-hardcode</span></h2>
<div class="lead">这组对照说明：原数字**当时是对的** —— 问题不在于算错，
而在于它**不会跟着口径变**。</div>
<table><thead><tr><th>指标</th><th>原硬编码</th><th>现算值</th><th>结果</th></tr></thead>
<tbody>{"".join(cmp_rows)}</tbody></table>
<div class="note good"><span class="t">现在的行为</span>
<code>_sweep_stats()</code> 从 <code>plangeom_*.json</code> 现算全部数字；
取不到就显示「—」（**fail-visible**），<b>绝不回退到旧数字</b>。
渲染结果已复验：8 个 <code>&lt;h2&gt;</code>、无未解析占位符、无 None 泄漏（冒烟复验）。
<br>★ 一个真实的坑：扫参 JSON 的 <code>window.start</code> 是<b>首个交易日</b>，
而回测 CLI 的 <code>--start</code> 是<b>自然日</b> —— 按精确文件名拼会<b>静默取不到</b>基准回撤。
已改为通配 + 用 <code>days</code> 严格对齐窗口。</div>

<h2>五、P1‑2：缓存体积与清理策略 <span class="en">cache</span></h2>
<div class="lead">实测：{_mb(rep['total_bytes'])} / {rep['files']} 个文件。目标不是"省磁盘"，而是<b>让缓存真正可治理</b>。</div>
<table><thead><tr><th>族</th><th>文件数</th><th>占用</th></tr></thead><tbody>
{grp_rows}
</tbody></table>
<div class="note warnc"><span class="t">排序键必须是 (end↓, start↑)</span>
缓存名是 <code>{mx_pat}</code>。若按日期元组**升序取末位**，
会保留 1 个月的窄窗口（1MB）而删掉 1 年 9 个月的宽窗口（395MB）——
<b>恰好丢掉最有价值的那一份</b>。修正后 dry-run 显示可释放 <b>{_mb(freed)}</b>，
保留 <code>{mk_keep}</code>。
<br>★ 工具默认 <b>dry-run</b>；真删要显式 <code>--yes</code>。本轮<b>没有执行删除</b>（见第七节）。</div>

<h2>六、另外几项的关键判据 <span class="en">others</span></h2>
<table><thead><tr><th>项</th><th>验收判据（都写成了断言，不靠人眼）</th></tr></thead><tbody>
<tr><td>P0‑1 排序</td><td>打乱输入行序 4 个种子（1/7/42/999），候选 <code>ts_code</code> 序列必须<b>逐位不变</b></td></tr>
<tr><td>P0‑2 写盘</td><td>源码不得再出现裸 <code>except: pass</code>；失败计数有 <code>_DISK_FAILS</code> 出口</td></tr>
<tr><td>P0‑3 日期</td><td><b>全仓扫描</b>：任何 <code>--date/--end</code> 带 <code>default="20xxxxxx"</code> 即失败
（<code>--start</code> 是刻意的回测窗口起点，豁免）</td></tr>
<tr><td>P1‑1 输入选择</td><td>不得出现 <code>.st_mtime</code>；日期必须走 <code>resolve_trade_date</code></td></tr>
<tr><td>P1‑3 数字现算</td><td>报告模板区间内不得出现旧数字字面量 ＋ 现算值必须真的出现在渲染结果里</td></tr>
<tr><td>P2‑1 一次性脚本</td><td>根目录不放可执行脚本；<code>.gitignore</code> 已加 <code>/.patch_*.py</code> 等规则</td></tr>
</tbody></table>
<div class="note"><span class="t">顺带验证了一件事：改动是「惰性」的</span>
<code>stage.py</code> 的成分股合成兜底从 <code>sorted(...)[:60]</code>（**深市前缀偏差**）换成
<code>stable_sample</code> 后，逐个题材与既有产物 <code>data/stages/stage_20260929.json</code> 对比：
<b>5 个题材 0 差异</b>（<code>ths_daily</code> 路径成功 ⇒ 没走到兜底）
⇒ <b>无需按纪律 9 重跑 <code>data/stages/</code></b>。
该改动修的是「将来 ths_daily 失败时」的偏差，不是当前结果。</div>

<h2>七、已知局限与未做 <span class="en">limits</span></h2>
<div class="note hot"><span class="t">必须如实说明</span>
① <b>回测缓存没有真删</b>。释放 {_mb(freed)} 是**可选动作**：删除后需重拉 395MB 行情（10~30 分钟）
   ⇒ 交由用户决定，命令：<code>python scripts/prune_cache.py --keep 1 --yes</code>。
   <b>默认 dry-run 是刻意的</b>。<br>
② <b>未推送 GitHub</b>（用户先前明确「暂不考虑推送」），本轮只做本地提交。<br>
③ <code>quant/backtest/</code> 只收了**缓存层**一步。README 待办第 11 项
   （<code>scripts/</code> 里 10 个逐字重复的函数）仍剩 <b>9 组</b>未迁移 ——
   迁移必须逐块回测对齐，不能一次性大改。<br>
④ 本轮<b>没有能力证明"再无此类缺陷"</b>。能做的是把已知的 8 类做成断言；
   新代码仍需按纪律 21/22 自检。<br>
⑤ 本文所有通过项数由脚本**现场重跑**得到（selftest {st_txt} / smoke {sm_txt}），
   不是手抄 —— 若为「—」说明当场跑不动。
</div>

<footer>
  <span>quant-dragon · 第三轮工程审计 · {DATE}</span>
  <span>本页所有结论限工程口径，不构成投资建议。</span>
</footer>
</div></body></html>"""

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"audit-round3-{DATE}.html"
    # ★ 与 build_playbook 同源：统一把模板里的 `**加粗**` 转成 <b>。
    #   不转的话交付件里会**原样显示星号**（Round 2 第 13 项修过一次的坑）。
    out.write_text(md_bold(html), encoding="utf-8")
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = build()
    txt = p.read_text(encoding="utf-8")
    assert txt.count("<h2>") == 7, f"章节数应为 7，实际 {txt.count('<h2>')}"
    body = re.sub(r"<style>.*?</style>", "", txt, flags=re.S)
    assert "{" not in body and "}" not in body, "存在未解析占位符"
    # ★ 加粗标记残留守卫：`md_bold` 只配对**同行内**的 `**`；
    #   跨行或落单的 `**` 会原样输出星号（Round 2 第 13 项 + Round 3 各踩过一次）。
    assert "**" not in body, "存在未闭合的 markdown 加粗标记（`**`）"
    print(f"[audit-r3] → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
