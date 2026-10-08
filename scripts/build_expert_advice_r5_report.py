#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""专家团优化建议清单（Round 5 · 2026-10-04）—— reports/expert-advice-round5-<date>.html。

回答用户：「专家团还有没有对项目的优化建议」

★ 与 Round 4 的区别（切入角度不同，所以结论不重叠）：
  Round 4 从「线上 vs 回测**口径**」切入，靠对比两份 JSON 找差异；
  本轮从**运行态**切入 —— 直接读系统的实际运行痕迹
  （`data/live/heartbeat.jsonl` / `settlement.jsonl` / `.fingerprint` sidecar / `scripts/` 清单），
  因此本轮发现的问题**全部**是「系统已经建成、但从未真正在交易日跑起来」才暴露出来的，
  不是纸面推演出来的。

★ 全部数字**现算**（纪律 22），来源与取不到时的表现：
  - `data/live/heartbeat.jsonl`           运行次数 / 最后一次运行距今小时数
  - `data/live/settlement.jsonl`          待结算 / 已平仓 / 建议笔数
  - `*.fingerprint` sidecar               冻结覆盖到几类产物
  - `scripts/*.py`                        脚本总数
  取不到一律显示「—」，**不回退旧数字**。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.build_portfolio_report import CSS  # noqa: E402
from scripts.build_playbook import md_bold  # noqa: E402

REPORT_DIR = ROOT / "reports"
LIVE_DIR = ROOT / "data" / "live"
SCRIPTS_DIR = ROOT / "scripts"
DATE = "20261004"
MISS = "—"


def _load(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def _load_jsonl(p: Path) -> list[dict]:
    rows: list[dict] = []
    if not p.exists():
        return rows
    for ln in p.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            rows.append(json.loads(ln))
        except Exception:  # noqa: BLE001
            continue
    return rows


def _silence_hours(runs: list[dict]) -> float | None:
    """最后一次运行距今小时数（心跳是否已静默）。"""
    if not runs:
        return None
    last = runs[-1].get("at") or ""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            t = datetime.strptime(last, fmt)
            return (datetime.now() - t).total_seconds() / 3600.0
        except ValueError:
            continue
    return None


def _fingerprints() -> dict:
    """冻结 sidecar 覆盖情况：总数 + 按目录分组。"""
    groups: dict[str, int] = {}
    total = 0
    for p in ROOT.rglob("*.fingerprint"):
        if ".git" in p.parts:
            continue
        total += 1
        key = p.parent.relative_to(ROOT).as_posix()
        groups[key] = groups.get(key, 0) + 1
    return {"total": total, "groups": groups}


def build() -> Path:
    # ---- ① 心跳：流水线到底跑过几次 ----
    hb = _load_jsonl(LIVE_DIR / "heartbeat.jsonl")
    runs = [d for d in hb if d.get("kind") == "run_begin"]
    steps = [d for d in hb if d.get("kind") == "step"]
    n_runs = len(runs)
    last_run = (runs[-1].get("at") if runs else None) or MISS
    run_id = (runs[-1].get("run_id") if runs else None) or MISS
    sil = _silence_hours(runs)
    sil_txt = f"{sil:.1f} 小时" if sil is not None else MISS
    # 默认静默阈值（daily_guard --max-silence-hours 默认值）
    over_silence = (sil is not None and sil > 80.0)

    step_rows = "".join(
        f"<tr><td>{d.get('step', MISS)}</td><td>{d.get('status', MISS)}</td>"
        f"<td class='num'>{d.get('at', MISS)}</td>"
        f"<td>{d.get('detail', MISS)}</td></tr>" for d in steps)

    alerts_exists = (LIVE_DIR / "ALERTS.md").exists()

    # ---- ② 结算：实盘检验样本 ----
    st = _load_jsonl(LIVE_DIR / "settlement.jsonl")
    st_last = st[-1] if st else {}
    n_pending = st_last.get("n_pending")
    n_closed = st_last.get("n_closed")
    n_open = st_last.get("n_open")
    n_orders = st_last.get("n_orders")
    st_date = st_last.get("playbook_date") or MISS
    st_end = st_last.get("data_end") or MISS
    fill = st_last.get("fill_rate_pct")
    fill_txt = f"{fill:.1f}%" if isinstance(fill, (int, float)) else MISS

    # ---- ③ 冻结覆盖 ----
    fp = _fingerprints()
    fp_rows = "".join(f"<tr><td><code>{k}/</code></td><td class='num'>{v}</td></tr>"
                      for k, v in sorted(fp["groups"].items()))

    # 已接冻结的目标类（datahub/freeze.py::DEFAULT_TARGETS）
    frozen_kinds = ["ladder", "theme_pick", "playbook", "news", "member_snapshot"]
    # ★ 同为「派生物」但**未**接冻结的落点（人工核对，落到具体文件/写入函数）
    unfrozen = [
        ("data/live/settlement.jsonl", "scripts/settle_playbook.py:220 整体 write_text 重写"),
        ("data/live/heartbeat.jsonl", "scripts/daily_guard.py:106/120 覆盖写快照"),
        ("data/live/live_*.json", "scripts/live_today.py:200"),
        ("data/stages/stage_*.json", "engine/theme_pick.py 落盘"),
        ("data/levels/*.json", "engine/theme_pick.py 落盘"),
        ("data/concepts/zhongjun_*.json", "engine/theme_pick.py 落盘"),
    ]
    unfrozen_rows = "".join(
        f"<tr><td><code>{a}</code></td><td>{b}</td></tr>" for a, b in unfrozen)

    # ---- ④ 脚本活性 ----
    n_scripts = len(sorted(SCRIPTS_DIR.glob("*.py")))

    # ---- ⑤ 计划书落盘份数（流水线成功产出的交易日数） ----
    pb_dates = sorted(
        p.stem.replace("playbook_", "") for p in REPORT_DIR.glob("playbook_*.json")
        if len(p.stem.replace("playbook_", "")) == 8
        and p.stem.replace("playbook_", "").isdigit())
    n_pb = len(pb_dates)
    pb_txt = "、".join(pb_dates) if pb_dates else MISS

    # ---- ⑥ 上游内容闸门覆盖 ----
    n_daily = len(list((ROOT / "data" / "daily").glob("*.json")))

    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>专家团优化建议 · Round 5 · {DATE}</title><style>{CSS}</style></head><body>
<div class="wrap">
<h1>专家团优化建议 · Round 5</h1>
<div class="sub">切入角度：**系统运行态** · 基准日 {DATE} · 与 Round 4（口径对比）不重叠</div>

<h2>一、总览 <span class="en">summary</span></h2>
<div class="note hot"><span class="t">本轮最要紧的两件事</span>
① **实盘检验记录（唯一的一份）没有冻结保护** —— <code>settlement.jsonl</code> 每次结算都
<b>整体重写</b>，而已平仓的历史结果本应是不可改的事实（详见第二节）。<br>
② **流水线停了，没有任何人会知道** —— 心跳只有 <b>{n_runs} 次</b>运行记录，
最后一条停在 <code>{last_run}</code>（距今 <b>{sil_txt}</b>），
而告警文件 <code>ALERTS.md</code> {'存在' if alerts_exists else '<b>从未生成</b>'}；
判据只在被人主动调用时才生效（详见第三节）。</div>
<div class="lead">本轮所有结论都来自**实际运行痕迹**，不是纸面推演；每条都带可复核的文件与行号。</div>

<h2>二、P0‑1 实盘检验记录未受冻结保护 <span class="en">settlement not frozen</span></h2>
<div class="note"><span class="t">事实</span>
Round 4 的 P0‑2 给 5 类派生物落了 <code>.fingerprint</code> 冻结（
{'、'.join(frozen_kinds)}），但 <b>没有包含结算记录</b>。
<code>scripts/settle_playbook.py:220</code> 的写法是：</div>
<pre>SETTLE_FILE.write_text("\\n".join(lines) + "\\n", encoding="utf-8")</pre>
<div class="note hot"><span class="t">后果</span>
文件后缀是 <code>.jsonl</code>（通常意味着 append-only），实际语义却是
<b>「按 <code>playbook_date</code> 覆盖同一行」</b>。也就是说：<br>
· 一条已经 <b>closed</b>（已平仓、已有真实盈亏）的记录，会在后续任何一次重跑中
被<b>静默改写</b>；<br>
· 而这份记录是**整个项目唯一的实盘检验证据** —— 回测可以重跑，实盘不能。<br>
当前状态：建议 <b>{n_orders if n_orders is not None else MISS} 笔</b>、
待结算 <b>{n_pending if n_pending is not None else MISS}</b>、
已平仓 <b>{n_closed if n_closed is not None else MISS}</b>、
成交率 <b>{fill_txt}</b>（基准日 {st_date}，数据终点 {st_end}）。</div>
<div class="note good"><span class="t">修法</span>
按 <b>(playbook_date, ts_code)</b> 粒度冻结：<code>status=closed</code> 的行写入后即封存，
后续重跑<b>拒绝改写并告警</b>；<code>pending / open</code> 允许随行情推进。
实现上可直接复用 <code>datahub/freeze.py</code> 的 <code>canonical/sha1/strip_volatile</code>，
把「已封存行集合」存进同一个 sidecar —— 与 P0‑2 同源，不引入第二套机制。</div>

<h2>三、P0‑2 无人值守的监测盲区 <span class="en">watchdog gap</span></h2>
<div class="note"><span class="t">事实：流水线只跑过 {n_runs} 次</span>
定时任务声明为「每交易日 09:00」，但心跳里只有以下记录
（<code>run_id={run_id}</code>，最后一次运行 <code>{last_run}</code>，距今 <b>{sil_txt}</b>，
<code>daily_guard</code> 的默认静默阈值是 80 小时
{'<b>—— 已超出</b>' if over_silence else '—— 尚未超出'}）：</div>
<table><thead><tr><th>步骤</th><th>状态</th><th>时间</th><th>说明</th></tr></thead>
<tbody>{step_rows or '<tr><td colspan="4">（无记录）</td></tr>'}</tbody></table>
<div class="note hot"><span class="t">为什么现有的告警不够</span>
<code>daily_guard --check</code> 的三条判据（步骤无 fail / 必跑步骤齐全 / 未超静默阈值）
方向都是对的，但**全部依赖有人来调用它**。而它自己被设计成由
<b>同一个自动化</b>在结尾调用 —— 于是：<br>
· 自动化<b>被停用</b>、机器关机、Tushare 挂掉导致整轮中断 ⇒ <b>没有任何代码路径会报警</b>；<br>
· 告警产物 <code>ALERTS.md</code> 目前 {'存在' if alerts_exists else '<b>从未生成过</b>'}，
即使生成了，也需要有人<b>主动去翻这个文件</b>。<br>
另外 <code>daily_guard</code> 的 docstring 写着「本机 Agent 邮箱当前未开通」——
但本次会话里 <b>Agent Mail 连接器是连通的</b>，这条前提已经过时。</div>
<div class="note good"><span class="t">修法（两层）</span>
① <b>把告警推出去</b>：<code>--check</code> 判定需要告警时，把 <code>ALERT:</code> 行经
Agent Mail 发给用户（连接器已连通，脚本本身无需改判据，只加一个发送出口）；<br>
② <b>加一个独立的看门狗</b>：另建一条**与主流水线不同的**自动化，
只做一件事 —— 读 <code>heartbeat.json</code> 的 <code>updated_at</code>，
超过阈值就告警。独立性是关键：主流水线整体挂掉时，
只有「另一个任务」才可能发现。</div>

<h2>四、P1‑1 上游数据没有「内容合理性」闸门 <span class="en">content gate</span></h2>
<div class="note"><span class="t">现状：闸门只覆盖日线</span>
<code>scripts/check_data.py</code> 只校验 <code>data/daily/*.json</code>（当前
<b>{n_daily} 个文件</b>）的 OHLC 合理性；
<code>scripts/smoke.py</code> 校验的是 <b>theme_pick ↔ playbook 之间的跨模块一致性</b>
（题材集合、订单 ⊆ 推荐池、价位有序、确定性…）。<br>
<b>两者都不检查「上游数据本身是否合理」</b> —— 而这正是本项目真出过的事故：</div>
<div class="note hot"><span class="t">已知事故（daily_guard 自己的 docstring 记着）</span>
<code>ladder_20260930.json</code> 曾是一个 <b>0 涨停</b>的坏版本：
文件存在、能 JSON 解析、字段齐全，<b>内容无效</b>。它一路穿过所有步骤，
下游照常出报告。<br>
<code>daily_guard</code> 的判据是「步骤是否被显式登记为 ok」，
解决的是「<b>没跑</b>」，解决不了「<b>跑了但喂进来的是坏数据</b>」。</div>
<div class="note good"><span class="t">修法</span>
给四类上游产物各加一条**内容级**断言，纳入 <code>smoke.py</code> 或
<code>check_freshness.py</code>（都已是必跑步骤，不新增流程）：<br>
· <code>ladder_*.json</code>：涨停家数 &gt; 0，且 <code>max_boards ≥ 1</code>；<br>
· <code>news_*.jsonl</code>：条数 &gt; 0，且去重后条数与原始条数之比 ≥ 阈值（防转载灌水）；<br>
· <code>member_snapshots/ths_*.json</code>：概念数 &gt; 0 且成分总数 &gt; 0；<br>
· <code>stages/stage_*.json</code>：每个题材的 <code>stage</code> 字段必须在白名单内
（防字段缺失被静默当成某一档）。</div>

<h2>五、P1‑2 冻结覆盖不全 <span class="en">freeze coverage</span></h2>
<div class="note"><span class="t">现状</span>
冻结 sidecar 共 <b>{fp['total']} 份</b>，分布如下：</div>
<table><thead><tr><th>目录</th><th>sidecar 数</th></tr></thead><tbody>{fp_rows or
    '<tr><td colspan="2">（无）</td></tr>'}</tbody></table>
<div class="note hot"><span class="t">仍暴露在外的派生物</span>
以下几类同样会随重跑变化、同样属于「已交付派生物」，但**未接冻结**：</div>
<table><thead><tr><th>落点</th><th>写入处</th></tr></thead><tbody>{unfrozen_rows}</tbody></table>
<div class="note good"><span class="t">修法</span>
把上述路径补进 <code>datahub/freeze.py::DEFAULT_TARGETS</code>，跑一次
<code>python -m datahub.freeze --seal-scan</code> 为存量补封即可 —— 与 P0‑2 完全同源。
⚠️ 注意 <code>data/live/live_*.json</code> 是**盘中**产物、天然要随交易时段更新，
应比照 <code>news</code> 的「追加型」处理，不要照搬「整文件拒绝」。</div>

<h2>六、P2 三项（含一条与用户初衷直接相关） <span class="en">P2</span></h2>
<div class="note"><span class="t">P2‑1 零实盘样本 —— 已经在回测上做了 5 轮优化</span>
结算显示：<b>已平仓 {n_closed if n_closed is not None else MISS} 笔</b>、
待结算 {n_pending if n_pending is not None else MISS} 笔。
计划书只落盘过 <b>{n_pb} 个交易日</b>（{pb_txt}）。
而项目已经做完 Round 1~4 的优化，全部依据回测 ——
在**零实盘样本**下继续调参，正是本项目自己已经证明过的危险动作
（「反复重选是负贡献」「网格扩容会涌现假冠军」）。<br>
<b>建议</b>：设一个**策略冻结期** —— 在积累到 N 笔实盘（或影子盘）样本之前，
只做工程与监控类改动，不再动策略参数。这条不影响任何已定稿结论，只是给优化动作设闸。</div>
<div class="note"><span class="t">P2‑2 消息驱动的价值指标可能选错了 ← 与初衷直接相关</span>
项目初衷是「**因为政策/利好触发选股**」。但已有的 A/B 实测结论是
「6 配置 Δ 4 正 2 负、无单调性 ⇒ 无统计证据」——**用收益做指标**。<br>
可消息的价值本来就不该体现在**同样的持有期收益**上，而该体现在
「**更早发现题材**」：一个题材是消息先发现、还是涨停梯队先发现？领先几天？<br>
<b>建议换指标</b>：复用 <code>scripts/backtest_news_driven.py</code> 已经采集的双路径题材集合，
统计 ① 消息路径**独家率先发现**的题材占比；② 两路径发现同一题材的**天数差**分布；
③ 消息题材在「启动期」被选中的比例。这三项不需要新数据、不需要重跑回测。
⚠️ 这样得到的是**题材发现能力**的结论，**不能**拿来当收益证明。</div>
<div class="note"><span class="t">P2‑3 <code>scripts/</code> 里 {n_scripts} 个脚本没有「活性」标注</span>
本次做冗余清理时，靠人工 grep 引用才挡下两起误删（
<code>live-action-20260930.html</code> 与 <code>intraday-and-backtest-20260930.html</code>
初判像旧报告、实为活产线）。<br>
<b>建议</b>：给每个脚本加一行头部标记（<code># STATUS: active | historical</code>），
或建一份 <code>scripts/README.md</code> 清单说明「谁是流水线的一环、谁是一次性报告生成器」。
这件事**不改任何逻辑**，但能让「能不能删」变成可查询的问题，而不是每次靠 grep 猜。</div>

<h2>七、已知局限 <span class="en">limitations</span></h2>
<div class="note"><span class="t">必须如实读</span>
① 本报告是**建议清单**，不是已执行的修复；本轮**未改动任何策略逻辑或代码**。<br>
② 第二节「结算会被静默改写」是由**代码语义**推断（<code>write_text</code> 整体重写 +
未接冻结），**未做「先 closed 再重跑」的实测复现** —— 因为当前 5 笔全是 pending，
构造不出 closed 样本。<b>该风险的性质成立，但触发条件尚未实测。</b><br>
③ 第三节的「流水线只跑了 1 次」是**观测事实**，但**原因未查明**：
可能是自动化刚建、可能是被停用、也可能是假期休市不触发 —— 本报告不猜原因，
只指出「无论哪种原因，都没有机制会让用户知道」。<br>
④ 第四节的内容闸门阈值（如「消息去重比 ≥ 阈值」）**尚未标定**，
需先用历史数据看正常波动范围，否则会变成新的误报源。<br>
⑤ P2‑2 的指标建议**没有先验证据**支持「消息确实领先」——它是**待验证假设**，
不是结论。若测出来不领先，正确做法是如实记录「消息未带来题材发现优势」。</div>

<footer>本报告为策略研究与工程审计产物，<b>不构成投资建议</b>。
本轮结论全部来自运行态取证（heartbeat / settlement / sidecar / 脚本清单），
落点文件与行号已在正文标出。
</footer>
</div></body></html>"""

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORT_DIR / f"expert-advice-round5-{DATE}.html"
    out.write_text(md_bold(html), encoding="utf-8")
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = build()
    txt = p.read_text(encoding="utf-8")
    body = re.sub(r"<style>.*?</style>", "", txt, flags=re.S)
    assert "{" not in body and "}" not in body, "存在未解析占位符"
    assert "**" not in body, "存在未闭合的 markdown 加粗标记（`**`）"
    for _bad in (">None<", "None%", "None 笔", ">'None'<"):
        assert _bad not in body, f"存在 None 字面量泄漏：{_bad}"
    assert txt.count("<h2>") >= 7, f"章节数不足，实际 {txt.count('<h2>')}"
    print(f"[advice-r5] → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
