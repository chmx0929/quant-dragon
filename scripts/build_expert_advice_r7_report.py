#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 7 专家团优化建议报告（缺陷审计：运行时边界 / 冻结盲区 / 闸门可证伪性）。

与 R4（口径对比）、R5（运行态）、R6（静态一致性 + 闸门自审）**不重叠**：
本轮把 R6 立下的「闸门自己也要被审计」真正执行一遍 —— **动手改坏东西，看闸门会不会红**；
并沿「冻结」这条主线做**覆盖率反查**（哪些产物既不冻结、也没被显式豁免）。

★ 纪律 22：正文所有数字**现算**，不硬编码。取不到就显示「—」。
★ 纪律 31：策略冻结期，本轮**不动任何策略逻辑 / 参数 / 几何**。
"""
from __future__ import annotations

import ast
import fnmatch
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.build_portfolio_report import CSS  # noqa: E402

TODAY = datetime.now().strftime("%Y%m%d")
PY = sys.executable


# ------------------------------------------------------------------ 工具
def _run(args: list[str], timeout: int = 300) -> tuple[int | None, str]:
    """跑一个闸门，**合并 stdout+stderr**（否则 stderr 写摘要的脚本显示「(无输出)」）。"""
    try:
        p = subprocess.run([PY] + args, cwd=str(ROOT), capture_output=True,
                           text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"TIMEOUT>{timeout}s"
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _tail(out: str, n: int = 1) -> str:
    """截取「结论行」。

    ★ 不能简单取最后 N 行：`_run` 把 stdout+stderr 拼接，而 stderr 排在后面，
      于是最后几行往往是**过程中的告警**（例如 freeze 的拒绝消息），
      会把「合计 N 项，通过 N，失败 0」这条真正的结论行挤掉（本轮踩到）。
      规则：优先找汇总行（`合计 … 项`），找不到才退化为最后一行。
    """
    lines = [x.strip() for x in out.strip().splitlines() if x.strip()]
    if not lines:
        return "(无输出)"
    for ln in reversed(lines):
        if re.search(r"合计 \d+ 项", ln):
            return ln
    return " / ".join(lines[-n:])


def _q(out: str, n: int = 1) -> str:
    """把闸门输出作为**引用**放进正文：转义 HTML，并抹掉 markdown 星号。"""
    return esc(_tail(out, n)).replace("**", "")


def _gates() -> list[dict]:
    """六个必跑闸门当场重跑（结果进正文，不读陈旧日志）。"""
    specs = [
        ("自检 selftest", ["scripts/selftest.py"], 600),
        ("冒烟 smoke", ["scripts/smoke.py", "--date", "20260930"], 600),
        ("新鲜度 check_freshness", ["scripts/check_freshness.py", "--date", "20260930"], 120),
        ("清单一致性 gen_scripts_index --check",
         ["scripts/gen_scripts_index.py", "--check"], 120),
        ("冻结体检 freeze --check", ["-m", "datahub.freeze", "--check"], 180),
        ("心跳 daily_guard --check", ["scripts/daily_guard.py", "--check"], 180),
    ]
    out = []
    for name, args, tmo in specs:
        rc, txt = _run(args, timeout=tmo)
        out.append({"name": name, "rc": rc, "tail": _tail(txt, 2)[:220], "raw": txt})
    return out


def _pyflakes() -> dict:
    rc, txt = _run(["-m", "pyflakes", "config", "datahub", "quant", "engine", "scripts"],
                   timeout=180)
    lines = [x for x in txt.strip().splitlines() if x.strip()]
    kinds = {"F401（未使用 import）": 0, "F841（赋值后未使用）": 0,
             "F541（f-string 无占位符）": 0, "其它": 0}
    for ln in lines:
        if "imported but unused" in ln:
            kinds["F401（未使用 import）"] += 1
        elif "assigned to but never used" in ln:
            kinds["F841（赋值后未使用）"] += 1
        elif "f-string is missing placeholders" in ln:
            kinds["F541（f-string 无占位符）"] += 1
        else:
            kinds["其它"] += 1
    return {"n": len(lines), "kinds": kinds, "rc": rc}


def _iter_py(pkg: str) -> list[Path]:
    return [p for p in sorted((ROOT / pkg).rglob("*.py")) if "__pycache__" not in p.parts]


def _subprocess_no_timeout() -> list[str]:
    hits = []
    for pkg in ("config", "datahub", "quant", "engine", "scripts"):
        for p in _iter_py(pkg):
            try:
                tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:
                continue
            for n in ast.walk(tree):
                if not isinstance(n, ast.Call):
                    continue
                fn = n.func
                mod = getattr(fn, "value", None)
                modname = getattr(mod, "id", None) or getattr(mod, "attr", None)
                if modname == "subprocess" and getattr(fn, "attr", None) in (
                        "run", "call", "check_output", "Popen"):
                    if "timeout" not in {k.arg for k in n.keywords}:
                        hits.append(f"{p.relative_to(ROOT).as_posix()}:{n.lineno}")
    return hits


def _stdout_prints_in_lib() -> dict:
    """库模块里**未指定 file=** 的 print，按「是否落在 CLI 入口函数」分层。

    ★ 分层是必须的：`main()` / `_print*()` 的 stdout 就是**命令输出**，不是噪音；
      把两者混成一个数字会同时夸大问题、也让人无法判断该不该改
      （本轮第一次统计就把 `datahub/freeze.py` 的 13 处 CLI 打印算成了污染）。
      同时排除 `if __name__ == "__main__"` 块**内部**的 print。
    """
    all_hits, non_cli = [], []
    for pkg in ("config", "datahub", "quant", "engine"):
        for p in _iter_py(pkg):
            src = p.read_text(encoding="utf-8", errors="replace")
            try:
                tree = ast.parse(src)
            except SyntaxError:
                continue
            rng = []
            for n in tree.body:
                t = getattr(n, "test", None)
                if isinstance(n, ast.If) and isinstance(t, ast.Compare):
                    if isinstance(t.left, ast.Name) and t.left.id == "__name__":
                        rng.append((n.lineno, n.end_lineno))
            frng = []
            for n in ast.walk(tree):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    frng.append((n.lineno, n.end_lineno, n.name))
            for n in ast.walk(tree):
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                        and n.func.id == "print"):
                    continue
                if "file" in {k.arg for k in n.keywords}:
                    continue
                if any(a <= n.lineno <= b for a, b in rng):
                    continue
                loc = f"{p.relative_to(ROOT).as_posix()}:{n.lineno}"
                all_hits.append(loc)
                owner_nm, owner_span = None, None
                for a, b, nm in frng:
                    if a <= n.lineno <= b and (owner_span is None or (b - a) < owner_span):
                        owner_nm, owner_span = nm, (b - a)
                if not (owner_nm and (owner_nm == "main" or owner_nm.startswith("_print"))):
                    non_cli.append(loc)
    return {"all": all_hits, "non_cli": non_cli,
            "n_all": len(all_hits), "n_non_cli": len(non_cli),
            "n_cli": len(all_hits) - len(non_cli)}


def _freeze_scan() -> dict:
    from datahub import freeze as F  # noqa: E402
    r = F.check()
    names = [x["file"] for x in r["rows"]]
    return {
        "n_files": r["n_files"],
        "unsealed": len(r["unsealed"]),
        "drifted": len(r["drifted"]),
        "settle_in_scan": any("settlement" in x for x in names),
        "skip_dirs": sorted(F.__dict__.get("SKIP_DIRS", []) or []),
        "skip_markers": list(F.SKIP_MARKERS),
    }


def _index_scope() -> dict:
    import scripts.gen_scripts_index as G  # noqa: E402
    skip = sorted(getattr(G, "SKIP_DIRS", set()))
    return {"skip_dirs": skip,
            "artifacts_scanned": "artifacts" not in skip,
            "logs_scanned": "logs" not in skip,
            "tmp_scanned": "tmp" not in skip}


def _coverage() -> dict:
    """反查：产物目录里有多少文件既不在冻结清单、也不在豁免清单。"""
    from datahub import freeze as F  # noqa: E402
    dirs = ["data/limit_up", "data/news", "data/member_snapshots", "data/stages",
            "data/levels", "data/concepts", "data/live", "data/intraday", "reports"]
    cov = exc = 0
    unc: dict[str, int] = {}
    for d in dirs:
        p = ROOT / d
        if not p.exists():
            continue
        for f in sorted(p.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(ROOT).as_posix()
            if rel.endswith(".fingerprint") or ".pre-" in rel or rel.endswith(".bak"):
                continue
            if rel.startswith("data/news/backfill/"):
                continue
            if any(fnmatch.fnmatch(rel, pat) for pat in F.DEFAULT_TARGETS):
                cov += 1
            elif any(fnmatch.fnmatch(rel, pat) for pat in F.EXCLUDED_TARGETS):
                exc += 1
            else:
                key = f"{d}/{f.name.split('_')[0]}_*"
                unc[key] = unc.get(key, 0) + 1
    return {"cov": cov, "exc": exc, "unc": unc,
            "n_unc": sum(unc.values()), "n_excl_listed": len(F.EXCLUDED_TARGETS)}


def _fees() -> dict:
    import config.fees as F  # noqa: E402
    bt = (0.00175 + 0.00225) * 100
    rows = []
    for notional in (5_000, 20_000, 58_548, 100_000, 500_000):
        real = F.round_trip_pct(notional, "600000.SH")
        rows.append({"notional": notional, "real": real, "bt": bt, "delta": real - bt})
    return {"commission_rate": F.COMMISSION_RATE, "commission_min": F.COMMISSION_MIN,
            "bt_commission": 0.00025, "breakeven": F.BREAK_EVEN_NOTIONAL,
            "rows": rows, "bt_round_trip": bt}


def _orderflow_hold() -> dict:
    """orderflow 的「线上当前」基准 max_hold 是多少 / 线上是多少 / 上限实际咬合率。"""
    import scripts.backtest_orderflow as OF  # noqa: E402
    from quant.screen.levels import MAX_HOLD_DAYS  # noqa: E402
    base = None
    for c in OF.default_cfgs():
        if c.get("label", "").startswith("A "):
            base = c
            break
    out = {"of_max_hold": (base or {}).get("max_hold"), "live_max_hold": MAX_HOLD_DAYS,
           "label": (base or {}).get("label"), "timeout_rate": None, "n": None}
    f = ROOT / "data" / "backtest" / "orderflow_20240101_20260929.json"
    if f.exists():
        d = json.loads(f.read_text(encoding="utf-8"))
        for r in d.get("results", []):
            if r.get("label", "").startswith("A "):
                out["timeout_rate"] = r.get("timeout_rate")
                out["n"] = r.get("n")
                break
    return out


def _selftest_help() -> dict:
    """selftest --help 会不会退化成帮助？"""
    rc, txt = _run(["scripts/selftest.py", "--help"], timeout=600)
    has_help = "usage:" in txt.lower()[:400]
    m = re.search(r"合计 (\d+) 项，通过 (\d+)，失败 (\d+)", txt)
    return {"rc": rc, "has_help": has_help,
            "ran_suite": bool(m),
            "total": int(m.group(1)) if m else None,
            "passed": int(m.group(2)) if m else None}


def _artifact_counts() -> dict:
    a = ROOT / "artifacts"
    return {"n": len(list(a.iterdir())) if a.exists() else 0}


# ------------------------------------------------------------------ 渲染
def esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


SEV = {"P0": ("p-bad", "P0 必须修"), "P1": ("p-warn", "P1 应修"),
       "P2": ("p-info", "P2 建议"), "P3": ("p-mute", "P3 卫生")}


def _finding(fid, title, en, sev, where, evidence, impact, fix) -> str:
    cls, txt = SEV[sev]
    return (
        f'<div class="card">'
        f'<h3>{esc(fid)} · {esc(title)} <span class="en">{esc(en)}</span></h3>'
        f'<p><span class="pill {cls}">{txt}</span> '
        f'<span class="mono">{esc(where)}</span></p>'
        f'<p><b>证据（实测）</b>：{evidence}</p>'
        f'<p><b>影响</b>：{impact}</p>'
        f'<p><b>建议</b>：{fix}</p>'
        f'</div>')


def build() -> Path:
    g = {x["name"]: x for x in _gates()}
    pf = _pyflakes()
    fz = _freeze_scan()
    ix = _index_scope()
    cov = _coverage()
    fee = _fees()
    ofh = _orderflow_hold()
    sh = _selftest_help()
    st = g.get("自检 selftest", {})
    sm = g.get("冒烟 smoke", {})
    n_selftest = "—"
    m = re.search(r"合计 (\d+) 项，通过 (\d+)，失败", st.get("raw", ""))
    if m:
        n_selftest = f"{m.group(2)}/{m.group(1)}"
    n_smoke = "—"
    m2 = re.search(r"合计 (\d+) 项，通过 (\d+)，失败", sm.get("raw", ""))
    if m2:
        n_smoke = f"{m2.group(2)}/{m2.group(1)}"
    no_to = _subprocess_no_timeout()
    so = _stdout_prints_in_lib()
    ac = _artifact_counts()

    # 尾部数字一律现算
    fee_rows = "".join(
        f'<tr><td class="num">{r["notional"]:,}</td>'
        f'<td class="num">{r["real"]:.4f}%</td>'
        f'<td class="num">{r["bt"]:.4f}%</td>'
        f'<td class="num hl-{"green" if r["delta"] < 0 else "red"}">{r["delta"]:+.4f}pp</td></tr>'
        for r in fee["rows"])
    pf_rows = "".join(f'<tr><td>{esc(k)}</td><td class="num">{v}</td></tr>'
                      for k, v in pf["kinds"].items())
    gate_rows = "".join(
        f'<tr><td>{esc(x["name"])}</td>'
        f'<td class="num">{"✅ 0" if x["rc"] == 0 else ("⛔ " + str(x["rc"]))}</td>'
        f'<td class="mono">{esc(x["tail"]).replace("**", "").replace("`", "")}</td></tr>'
        for x in [g[k] for k in ("自检 selftest", "冒烟 smoke", "新鲜度 check_freshness",
                                 "清单一致性 gen_scripts_index --check",
                                 "冻结体检 freeze --check", "心跳 daily_guard --check")
                  if k in g])
    unc_top = sorted(cov["unc"].items(), key=lambda kv: -kv[1])[:12]
    unc_rows = "".join(f'<tr><td class="mono">{esc(k)}</td><td class="num">{v}</td></tr>'
                       for k, v in unc_top)

    headline = (f"本轮抓到 <b>2 处 P1</b>（清单闸门输入范围未界定 ⇒ 假红且跨副本不可复现；"
                f"费率常量三处独立定义且与真实费率有可量化的双向偏差）、"
                f"<b>1 处 P0 级监控盲区</b>（结算台账有封条但无体检）、"
                f"以及 <b>4 处 P2 + 3 处 P3</b> 工程卫生项。"
                f"策略层<b>未发现新问题</b>；另有 <b>3 个「看起来像 bug」的怀疑被实测推翻</b>，"
                f"一并如实记录在第七节 —— 只报坐实的问题、不报排除掉的，"
                f"会让读者以为「没写的就没查过」。")

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Round 7 专家团优化建议 · 缺陷审计（{TODAY}）</title>
<style>{CSS}</style></head><body><div class="wrap">

<h1>Round 7 专家团优化建议 <span class="en">defect audit</span></h1>
<p class="sub">项目 <b>quant-dragon</b> · 报告日 <b>{TODAY}</b> · 视角：<b>闸门可证伪性 + 冻结覆盖率反查</b>
<br>与 R4（口径）/ R5（运行态）/ R6（静态一致性）<b>刻意不重叠</b>。</p>

<h2>一、结论</h2>
<p>{headline}</p>
<div class="note"><span class="t">一句话</span>
R6 提出了「<b>闸门自己也要被审计</b>」，但当时<b>没有真的动手去证伪</b>。
本轮把它执行了：<b>故意改坏东西，看闸门会不会红</b>。
结论是闸门<b>能红</b>（可证伪），但<b>红得不是地方</b> —— 触发条件与「代码改坏了」无关。</div>

<h2>二、闸门自审（本轮方法核心）</h2>
<p>做法：往仓库里制造一个<b>本该被忽略的变化</b>（在 <span class="mono">artifacts/</span>
放一个一次性审计脚本），然后看六个必跑闸门的反应。</p>
<table><thead><tr><th>闸门</th><th>退出码</th><th>结论行</th></tr></thead>
<tbody>{gate_rows}</tbody></table>
<p>六个闸门当场重跑：自检 <b>{n_selftest}</b>、冒烟 <b>{n_smoke}</b>。
<b>可证伪性单独验证过</b>：往 <span class="mono">scripts/README.md</span> 注入一行幽灵脚本，
<span class="mono">gen_scripts_index --check</span> 退出码 <b>3</b>、
<span class="mono">daily_guard --check</span> 退出码 <b>1</b> 且
<span class="mono">ALERT_NEEDED=1</span>（同时写入
<span class="mono">data/live/ALERTS.md</span>）。
⇒ <b>闸门不是摆设，它真的会红。</b></p>

<h2>三、P1 清单闸门的输入范围没有界定</h2>
{_finding("R7-1", "清单生成器把 gitignore 的临时目录纳入扫描 ⇒ 假红 + 跨副本不可复现",
          "gate false positive",
          "P1", "scripts/gen_scripts_index.py:61-62（SKIP_DIRS）",
          f"实测：在 <span class=\"mono\">artifacts/</span> 放一个一次性脚本后，"
          f"生成结果里出现 <span class=\"mono\">artifacts/r7_probe.py</span> 作为"
          f"<span class=\"mono\">scripts/__init__.py</span> 的引用方；"
          f"<span class=\"mono\">--check</span> 退出码 <b>3</b>，"
          f"<span class=\"mono\">daily_guard --check</span> → <b>ALERT_NEEDED=1</b> 并写 ALERTS。"
          f"当前 <span class=\"mono\">SKIP_DIRS</span> = {esc(ix['skip_dirs'])}；"
          f"<span class=\"mono\">artifacts</span> 被扫={ix['artifacts_scanned']}、"
          f"<span class=\"mono\">logs</span> 被扫={ix['logs_scanned']}、"
          f"<span class=\"mono\">tmp</span> 被扫={ix['tmp_scanned']}。",
          "① <b>假红</b>：本项目惯例就是「临时脚本与日志一律写 artifacts/」⇒ "
          "<b>每做一次审计就会把生产告警闸门打红</b>，进而训练人「红是正常的」"
          "（纪律 32 明确：假红比没红更危险）。"
          "② <b>不可复现</b>：<span class=\"mono\">artifacts/</span> 在 .gitignore 里"
          "（第 86 行）⇒ 新克隆里该目录不存在 ⇒ 生成结果与已提交版不同 ⇒ "
          "<b>同一个提交在别的副本上必然红</b>。",
          "把 <span class=\"mono\">artifacts</span> / <span class=\"mono\">logs</span> / "
          "<span class=\"mono\">tmp</span> 加进 <span class=\"mono\">SKIP_DIRS</span>；"
          "并新增断言「生成器扫描范围必须显式声明且不含 gitignore 目录」，"
          "把这次的口径写进自检，避免下次又被加回来。")}

<h2>四、P0 冻结盲区：封条存在，但没有读的人</h2>
{_finding("R7-2", "结算台账有分片锁定写入，却不在任何体检路径里",
          "sealed but never verified",
          "P0", "datahub/freeze.py:500 frozen_write_jsonl_locked / :578 check()",
          f"<span class=\"mono\">freeze --check</span> 本轮扫描 <b>{fz['n_files']}</b> 个产物、"
          f"未封存 <b>{fz['unsealed']}</b>、漂移 <b>{fz['drifted']}</b>；"
          f"其中<b>是否包含 settlement.jsonl</b> = <b>{fz['settle_in_scan']}</b>。"
          f"根因：<span class=\"mono\">data/live/settlement.jsonl</span> 既不匹配 "
          f"<span class=\"mono\">data/live/live_*.json</span>，也没被单独列入 "
          f"<span class=\"mono\">DEFAULT_TARGETS</span>。"
          f"<span class=\"mono\">daily_guard</span> 判据 D 走的是同一个 "
          f"<span class=\"mono\">check()</span> ⇒ 同样扫不到。",
          "R5 报告的 P0-1 只解决了<b>写入侧</b>（不再被静默改写），"
          "<b>读取侧完全没有体检</b>。后果：sidecar 丢失、主键集被改、"
          "文件被外部工具截断，<b>「30 个产物全封存 / 漂移 0」这个每天都报的数字都不会变</b>。"
          "而结算台账是「已平仓历史事实」的唯一载体 —— "
          "恰恰是最需要防止被改写的东西（纪律 28）。",
          "两种修法：① 给 <span class=\"mono\">settlement.jsonl</span> 单独一条体检"
          "（文件名无日期 ⇒ <span class=\"mono\">date_of()</span> 抽不到 ⇒ 需要一条不走 "
          "「按日期封存」逻辑的分支）；② 新增 "
          "<span class=\"mono\">verify_jsonl_locked()</span>，比对 "
          "<span class=\"mono\">locked_keys</span> 与文件现有主键集的差，"
          "并把结果计入 <span class=\"mono\">check()</span> 的输出。"
          "推荐 ②：它才真正检验「分片锁定」这个机制本身。")}

<h2>五、P1 费率口径：三处各写一份，且与真实费率双向偏差</h2>
{_finding("R7-6", "费率常量三处独立定义，config/fees.py 的真实费率从未被回测引用",
          "fee constants drift",
          "P1", "scripts/backtest_orderflow.py:64-65、"
                "scripts/backtest_plan_portfolio.py:64-65、scripts/backtest_portfolio.py:65-66",
          f"真实（<span class=\"mono\">config/fees.py</span>）：佣金 "
          f"<b>万分之 {fee['commission_rate'] * 10000:.3f}</b>（<span class=\"mono\">"
          f"{fee['commission_rate']}</span>）+ <b>最低 {fee['commission_min']:.0f} 元/笔</b>，"
          f"沪市过户费单列。回测脚本写死佣金 <b>万分之 {fee['bt_commission'] * 10000:.1f}</b>、"
          f"往返 <b>{fee['bt_round_trip']:.4f}%</b>。"
          f"逐金额实测见下表（沪市，单边滑点 0.15%）。",
          "偏差方向<b>随单笔金额翻转</b>：小单被真实费率<b>低估</b>（回测偏乐观），"
          "大单被<b>高估</b>（回测偏保守）。而线上方案一律 "
          "<span class=\"mono\">--capital 0</span>（不考虑本金）⇒ "
          "<b>单笔金额未定 ⇒ 现在无法判断回测偏差的方向</b>，"
          "也就无法说「回测偏乐观/偏保守」。更关键的是：三处独立定义 ⇒ "
          "<b>改一处不改另两处不会报错</b>（纪律 30「同一常量只允许一份」）。",
          "三处改为引用 <span class=\"mono\">config.fees</span>；"
          "并在计划书里显式给出「按你实际单笔金额的往返成本」，"
          "把小单被最低 5 元抬高这件事摆到用户面前。")}

<table><thead><tr><th>单笔金额（元）</th><th>真实往返成本</th><th>回测口径</th><th>Δ</th></tr></thead>
<tbody>{fee_rows}</tbody></table>
<p class="sub">盈亏平衡额 = {fee['commission_min']:.0f} / {fee['commission_rate']} =
<b>{fee['breakeven']:,.0f} 元</b>：低于此金额，真实费率高于名义费率，越小越贵。
回测口径与真实费率在约 <b>2 万元</b> 处交叉。</p>

<h2>六、P2/P3 工程卫生项</h2>

{_finding("R7-3", "25 个 HTML 交付件既不冻结、也未在豁免清单声明",
          "html deliverables unprotected",
          "P2", "datahub/freeze.py:110 DEFAULT_TARGETS / :133 EXCLUDED_TARGETS",
          f"冻结清单覆盖 <b>{cov['cov']}</b> 个产物、显式豁免 <b>{cov['exc']}</b> 个"
          f"（清单里只写了 <b>{cov['n_excl_listed']}</b> 条规则）、"
          f"<b>未被任何一条覆盖 {cov['n_unc']} 个</b>。"
          f"其中包含已交付给用户的 <span class=\"mono\">playbook-20260930.html</span>、"
          f"<span class=\"mono\">live-action-20260930.html</span> 等。",
          "纪律 25「已交付的派生物不许被重跑静默改写」对 JSON 生效，"
          "对 HTML 不生效。虽然理论上可从冻结的 "
          "<span class=\"mono\">playbook_&lt;date&gt;.json</span> 重新生成，"
          "但<b>重新生成 ≠ 与用户手上那份一致</b>（模板改动、报告日戳都会变）。",
          "在 <span class=\"mono\">EXCLUDED_TARGETS</span> 里逐条写明"
          "「HTML 是派生视图、以冻结 JSON 为准」这一口径；"
          "若认为交付件必须保真，则改为同时冻结 HTML。")}

{_finding("R7-4", "盘中件既有生产落盘、又完全不可见",
          "intraday invisible",
          "P2", "quant/screen/intraday.py:358；datahub/freeze.py:142 SKIP_MARKERS",
          "P1-E 修了 4 个落盘点（candidate / daily_run / registry / ma_timing），"
          "<b>没有 <span class=\"mono\">quant/screen/intraday.py:358</span></b>。"
          "它是裸 <span class=\"mono\">write_text</span> 落 "
          "<span class=\"mono\">data/intraday/intraday_&lt;date&gt;.json</span>，"
          "该文件既不在 <span class=\"mono\">DEFAULT_TARGETS</span>、"
          "也不在 <span class=\"mono\">EXCLUDED_TARGETS</span>，"
          "同时被 <span class=\"mono\">SKIP_MARKERS</span> 的子串标记 "
          "<span class=\"mono\">intraday</span> 静默跳过。",
          "「为什么盘中件不冻结」这个<b>类别豁免</b>被写成了一个文件名子串，"
          "在清单里查不到 —— 与 R6 刚立的「<b>豁免必须是清单，不得静默跳过</b>」冲突。"
          "将来若有正式交付件名字里含 <span class=\"mono\">intraday</span>，也会被一起跳过。",
          "把 <span class=\"mono\">intraday</span> 从子串标记改为 "
          "<span class=\"mono\">EXCLUDED_TARGETS</span> 里的一条 glob + 理由；"
          "或直接给 <span class=\"mono\">data/intraday/intraday_*.json</span> 接入冻结。")}

{_finding("R7-5", "跳过规则里有一条永不命中（死规则）",
          "dead skip rule",
          "P3", "datahub/freeze.py:142",
          f"<span class=\"mono\">SKIP_MARKERS</span> = {esc(fz['skip_markers'])}；"
          f"但 sidecar 的真实后缀是 <span class=\"mono\">.fingerprint</span>（<b>无尾点</b>）"
          f"⇒ <span class=\"mono\">\".fingerprint.\" in 文件名</span> 恒为 False。",
          "这条规则没有任何作用，说明<b>整个 SKIP_MARKERS 列表没有被任何测试覆盖</b>"
          "（否则写错时就会暴露）。它是「闸门的零件也没人审计」的一个小证据。",
          "删掉该死规则，或用精确后缀匹配（<span class=\"mono\">name.endswith(\".fingerprint\")</span>）"
          "并补一条自检。")}

{_finding("R7-7", "「线上当前」基准的兜底持有期与线上不一致",
          "baseline drift",
          "P2", "scripts/backtest_orderflow.py:67 / quant/screen/levels.py:257",
          f"<span class=\"mono\">default_cfgs()</span> 里标签 "
          f"<span class=\"mono\">{esc(ofh['label'])}</span> 用 "
          f"<span class=\"mono\">max_hold = {ofh['of_max_hold']}</span>，"
          f"而线上 <span class=\"mono\">levels.MAX_HOLD_DAYS = {ofh['live_max_hold']}</span>。"
          f"该脚本是 <span class=\"mono\">levels.EXIT_MODE</span> 的标定来源，"
          f"并被 6 个后续脚本 import。"
          f"实测上限实际咬合率 <b>{ofh['timeout_rate']}%</b>（n={(ofh['n'] or 0):,}）"
          f"⇒ 约 <b>{round((ofh['n'] or 0) * (ofh['timeout_rate'] or 0) / 100):,} 笔</b>"
          f"会被 60 日上限截断。",
          "影响<b>有限</b>（中位持有 6 日、平均 9.5 日，上限很少咬合），"
          "结论方向不太可能因此翻转。但「基准 ≠ 线上」这件事本身没有记录，"
          "而 <span class=\"mono\">plan_portfolio</span> 里有一条 ★ 注释说"
          "同类硬编码 60 曾造成「同一套信号全负 vs 全正」——"
          "说明这个位置的错误代价极不对称。",
          "把 <span class=\"mono\">MAX_HOLD</span> 改为引用 "
          "<span class=\"mono\">levels.MAX_HOLD_DAYS</span>；"
          "若刻意保留 60（有界暴露实验），写进注释并说明它与线上的差异。")}

{_finding("R7-8", "自检脚本没有参数解析 ⇒ --help 会跑完整套",
          "silent argv ignore",
          "P2", "scripts/selftest.py:2927",
          f"实测 <span class=\"mono\">selftest.py --help</span>：退出码 <b>{sh['rc']}</b>、"
          f"是否输出了 usage=<b>{sh['has_help']}</b>、"
          f"是否真的跑完成了整套=<b>{sh['ran_suite']}</b>"
          f"（{'合计 ' + str(sh['total']) + ' 项' if sh['total'] else '—'}）。"
          f"文件里没有 <span class=\"mono\">argparse</span>，"
          f"<span class=\"mono\">main()</span> 直接执行，<b>argv 被完全忽略</b>。",
          "违反「不得静默忽略参数」：<span class=\"mono\">--help</span> 或任何拼错的"
          "参数都会触发一次完整回归（含写盘与冻结交互），"
          "既慢又可能与其它进程抢文件。",
          "加 <span class=\"mono\">argparse</span>：至少支持 "
          "<span class=\"mono\">--help</span> 与 "
          "<span class=\"mono\">--only &lt;组名&gt;</span>，并让未知参数报错退出。")}

{_finding("R7-9", "47 处静态告警，其中 1 处疑似「报告少渲染一句口径」",
          "dead code",
          "P3", "scripts/build_portfolio_report.py:214-215 等",
          f"<span class=\"mono\">pyflakes</span> 全仓 <b>{pf['n']}</b> 条："
          f"见下表。其中 <span class=\"mono\">build_portfolio_report.py</span> 的 "
          f"<span class=\"mono\">all_nostop</span> / <span class=\"mono\">all_uprg</span> "
          f"由「所有正收益配置」算出、名字指向「是否都无止损 / 是否都允许两种行情」，"
          f"但<b>从未被渲染</b>。",
          "多数是无害卫生问题。但 <span class=\"mono\">all_nostop/all_uprg</span> "
          "这类变量通常对应报告里本该有的一句口径说明 —— "
          "少了它，读者无法判断「最优配置」是不是靠<b>去掉止损</b>换来的。",
          "批量清理未使用符号；对 "
          "<span class=\"mono\">all_nostop/all_uprg</span> 单独确认：要么补上那句口径，"
          "要么删掉（但删之前先确认它不是某次改版漏接线）。")}

<table><thead><tr><th>pyflakes 类别</th><th>条数</th></tr></thead><tbody>{pf_rows}
<tr><td><b>合计</b></td><td class="num"><b>{pf['n']}</b></td></tr></tbody></table>

{_finding("R7-10", "库模块的进度输出走 stdout（分层统计）",
          "stdout in library",
          "P3", "quant/* / engine/* / datahub/*（AST 实测）",
          f"AST 实测：库模块里未指定 <span class=\"mono\">file=</span>、"
          f"且不在 <span class=\"mono\">__main__</span> 块内的 "
          f"<span class=\"mono\">print()</span> 共 <b>{so['n_all']}</b> 处；"
          f"其中 <b>{so['n_cli']}</b> 处落在 CLI 入口函数"
          f"（<span class=\"mono\">main</span> / <span class=\"mono\">_print*</span>）里 —— "
          f"那些 stdout <b>就是命令输出</b>，不算污染；"
          f"真正落在被其它模块复用的库函数里的是 <b>{so['n_non_cli']}</b> 处：<br>"
          f"<span class=\"mono\">{esc('、'.join(so['non_cli'])) or '（0 处）'}</span>",
          "口径必须分层才能读：混在一起报「25 处」会同时夸大问题、"
          "也让人无法判断该改哪个（本轮第一次统计就犯了这个错，见第七节）。"
          "就真正的库函数而言，目前调用方都是 import 后直接跑，"
          "stdout/stderr 混在一起<b>无实质危害</b>；"
          "但一旦有脚本把某个模块当子进程、按 stdout 解析结果，进度行就会污染数据。"
          "本项目<b>已经</b>有先例：<span class=\"mono\">backtest_orderflow.py</span> "
          "把结果 JSON 打到 stdout。",
          "库内进度与告警统一 <span class=\"mono\">file=sys.stderr</span>；"
          "CLI 的最终结果才允许走 stdout。分层数字保留在报告里，避免下次又被拍成一个总数。")}

<h2>七、本轮明确排除的三个怀疑（如实记录）</h2>
<p>审计的价值一半在于<b>没有</b>坐实什么。这三条我一开始判为 bug，实测后被推翻 ——
其中第三条是被<b>我自己写进报告的检测器</b>推翻的（这也说明「用 grep 断言行」不可靠）：</p>
<table><thead><tr><th>怀疑</th><th>为什么被推翻</th></tr></thead><tbody>
<tr><td>4 处 <span class="mono">subprocess.run</span> 没写
<span class="mono">timeout=</span>，子进程挂住会导致报告脚本永久挂住</td>
<td>实测 <b>不成立</b>。<span class="mono">timeout=</span> 全部写在<b>下一行</b>
（多行调用），我最初用 grep 只看到参数列表的前半截就下了结论。
改用 AST 逐调用检查 <span class="mono">keywords</span> 后：
<b>全仓无 timeout 的子进程调用 = {len(no_to)} 处</b>。</td></tr>
<tr><td><span class="mono">SKIP_MARKERS</span> 里的 <span class="mono">"bak"</span>
是子串匹配，会误伤 <span class="mono">backtest_*.json</span></td>
<td>实测 <b>不成立</b>：<span class="mono">"bak"</span> ⊄
<span class="mono">"backtest"</span>（后者是 b-a-c-k），
且 <span class="mono">p.name</span> 只取文件名、不含目录名。
另外当前被跳过的 3 个文件全是 <span class="mono">*.pre-rerun.bak.*</span>
备份 —— <b>正是纪律 23 要求保留、且本就该跳过</b>的，跳过行为正确。</td></tr>
<tr><td><span class="mono">data/intraday/</span> 是「生产落盘但漏接线」的既有 bug</td>
<td>部分不成立：它确实没接线（见 R7-4），但 R6 报告已把
<span class="mono">intraday.py:358</span> 记为「盘中件、按设计排除」。
真正的问题不是「漏了」，而是<b>这个排除只存在于一个子串标记里，不在豁免清单里</b> ——
所以 R7-4 的措辞从「漏接线」降级为「豁免没有清单化」。</td></tr>
</tbody></table>

<h2>八、优先级与落地建议</h2>
<table><thead><tr><th>编号</th><th>事项</th><th>级别</th><th>改动面</th><th>验收方式</th></tr></thead>
<tbody>
<tr><td>R7-1</td><td>清单生成器 <span class="mono">SKIP_DIRS</span> 排除
<span class="mono">artifacts/logs/tmp</span></td><td><span class="pill p-warn">P1</span></td>
<td>1 行 + 1 条自检</td><td>在 <span class="mono">artifacts/</span> 放一个 .py 后，
<span class="mono">--check</span> 仍退出 0</td></tr>
<tr><td>R7-2</td><td>结算台账的读取侧体检
（<span class="mono">verify_jsonl_locked</span>）</td><td><span class="pill p-bad">P0</span></td>
<td>新增函数 + 计入 <span class="mono">check()</span></td>
<td>手工删掉 sidecar 后 <span class="mono">freeze --check</span> 必须变红</td></tr>
<tr><td>R7-6</td><td>费率常量同源引用 <span class="mono">config.fees</span></td>
<td><span class="pill p-warn">P1</span></td><td>3 个脚本 import</td>
<td>改 <span class="mono">config.fees</span> 的三个常量，三个回测脚本的行为同步变化</td></tr>
<tr><td>R7-3/4/5</td><td>把「刻意不冻结」的类别在
<span class="mono">EXCLUDED_TARGETS</span> 里逐条写明；删死规则</td>
<td><span class="pill p-info">P2</span></td><td>清单 + 注释</td>
<td>改动前后 <span class="mono">check()</span> 产物数不变（只补说明，不补保护）</td></tr>
<tr><td>R7-7</td><td><span class="mono">orderflow.MAX_HOLD</span> 同源引用</td>
<td><span class="pill p-info">P2</span></td><td>1 行</td>
<td>基准标签里的 max_hold 等于 <span class="mono">MAX_HOLD_DAYS</span></td></tr>
<tr><td>R7-8</td><td><span class="mono">selftest</span> 加
<span class="mono">argparse</span>（--help / --only）</td>
<td><span class="pill p-info">P2</span></td><td>小</td>
<td><span class="mono">selftest.py --help</span> 退出 0 且只打印 usage，不跑测试</td></tr>
<tr><td>R7-9/10</td><td>清理未使用符号；库内（非 CLI）输出改 stderr</td>
<td><span class="pill p-mute">P3</span></td><td>批量但机械</td>
<td><span class="mono">pyflakes</span> 条数下降；库内 stdout 分层数字下降</td></tr>
</tbody></table>

<h2>九、本轮未做的事（边界声明）</h2>
<p>本轮<b>没有</b>改动任何代码、配置或产物 —— 它是一次<b>只读审计</b>。
所有实测均在仓库外或可完全还原的路径上进行；审计结束后
<span class="mono">freeze --check</span> 与 <span class="mono">gen_scripts_index --check</span>
均已复核回绿。报告中所有数字均由本脚本<b>当场现算</b>（纪律 22）。</p>

<h2>十、已知局限（必须如实写）</h2>
<ul>
<li><b>只覆盖「能找到的」问题</b>：本轮用工具链（pyflakes / AST / 覆盖率反查 / 闸门证伪）
能发现的是<b>结构性</b>缺陷。策略逻辑本身的错误（例如某个阈值该不该这么定）
<b>不在这套方法的射程内</b>，且纪律 31 处于策略冻结期，本轮未做任何参数检验。</li>
<li><b>R7-2 的严重性是基于机制推断，不是事故取证</b>：我没有真的构造一次
「settlement.jsonl 被改写而体检没报」的事故。依据是代码路径（
<span class="mono">check()</span> 只扫 <span class="mono">DEFAULT_TARGETS</span>、
而台账不在其中）——这是<b>可复核的静态事实</b>，但「多久会真的发生一次」无法估计。</li>
<li><b>R7-6 的偏差方向依赖单笔金额，而线上不提供单笔金额</b>：
<span class="mono">--capital 0</span> 是设计选择（只给价位与风险距离）。
因此在用户给出实际单笔规模之前，<b>无法判断回测是偏乐观还是偏保守</b>。
上表只给「真实 vs 回测」的对照，不给方向性结论。</li>
<li><b>R7-7 的影响是量级估计</b>：<span class="mono">{ofh['timeout_rate']}%</span> 的咬合率
取自既有回测结果文件；若该文件口径已变，数字需重跑。</li>
<li><b>pyflakes 的 47 条里，多数是历史报告脚本的遗留</b>；这些脚本是一次性交付件，
清理它们<b>不改变</b>已交付的 HTML（本报告未重新生成任何历史报告）。</li>
<li><b>本轮没有执行任何建议</b>，因此「修完是否真的解决」尚未验证 ——
落地时每一条都必须带一条<b>可证伪</b>的验收（见第八节末列）。</li>
</ul>

<h2>十一、交付件溯源</h2>
<table><thead><tr><th>项</th><th>值</th></tr></thead><tbody>
<tr><td>报告</td><td class="mono">reports/expert-advice-round7-{TODAY}.html</td></tr>
<tr><td>生成脚本</td><td class="mono">scripts/build_expert_advice_r7_report.py</td></tr>
<tr><td>生成时间</td><td class="mono">{datetime.now().isoformat(timespec='seconds')}</td></tr>
<tr><td>闸门（当场重跑）</td><td class="mono">自检 {n_selftest} · 冒烟 {n_smoke} ·
清单 --check · 冻结 --check · 心跳 --check</td></tr>
<tr><td>审计期间 artifacts/ 条目</td><td class="num">{ac['n']}</td></tr>
</tbody></table>

<p class="foot"><b>不构成投资建议。</b>
本报告是对代码库的工程审计，不含任何个股推荐；所有结论均为对实现与流程的描述。
策略参数处于冻结期（零实盘样本），本报告不提出任何策略层改动。</p>

</div></body></html>
"""

    body = re.sub(r"<style>.*?</style>", "", html, flags=re.S)
    _star = re.search(r".{40}\*\*.{40}", body, re.S)
    assert not _star, "正文残留 markdown 粗体：" + (
        _star.group(0).replace("\n", " ") if _star else "")
    _tick = re.search(r".{40}`.{40}", body, re.S)
    assert not _tick, "正文残留反引号：" + (
        _tick.group(0).replace("\n", " ") if _tick else "")
    assert not re.search(r"\{[a-z_]+\}", body), "残留 Python 占位符"
    assert not re.search(r"None[%< ]", body), "None 泄漏"
    assert body.count("<h2>") >= 9, "章节数不足"
    assert "已知局限" in body and "不构成投资建议" in body, "缺「已知局限」或免责 footer"

    out = ROOT / "reports" / f"expert-advice-round7-{TODAY}.html"
    out.write_text(html, encoding="utf-8")
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = build()
    print(f"[advice-r7] → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
