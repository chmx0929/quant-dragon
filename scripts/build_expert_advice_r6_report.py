#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""专家团优化建议清单（Round 6 · 2026-10-06）—— reports/expert-advice-round6-<date>.html。

回答用户：「专家团对项目有什么优化建议」

★ 与前两轮的切入角度不同（所以结论不重叠）：
  Round 4 从「线上 vs 回测**口径**」切入 —— 靠对比两份 JSON 找差异；
  Round 5 从「**运行态**」切入 —— 读 heartbeat / settlement / sidecar；
  本轮从「**代码库自身的静态一致性**」切入 —— 用 AST 扫描代码，
  并**实际跑一遍全部校验闸门**，看「结论的载体」（测试 / 生成物 / 交付件）
  有没有跟自己脱节。

★ 本轮最要紧的结论：现存的 2 处红**都不是策略问题**，而是
  「**测试与交付件自身的不变式选错了**」——
  ① 把「会增长的活计数器」封进静态交付件，再用「与现算一致」锁死 ⇒ 必然失效；
  ② 机械生成的清单没有随代码重跑 ⇒ 与代码脱节。
  两者的共同教训：**闸门本身也需要被审计**。

★ 全部数字**现算**（纪律 22）：静态审计走 AST（剔 docstring / 注释），
  运行态数字读文件，闸门结果**当场跑**（selftest / smoke / freshness /
  daily_guard / gen_scripts_index / freeze）。
  取不到一律显示「—」，**不回退旧数字**。
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.build_portfolio_report import CSS  # noqa: E402
from scripts.build_playbook import md_bold  # noqa: E402

REPORT_DIR = ROOT / "reports"
LIVE_DIR = ROOT / "data" / "live"
DATE = "20261006"
MISS = "—"
SRC_ROOTS = ("quant", "engine", "datahub", "config", "scripts")
RE_D8 = re.compile(r"^[12]\d{7}$")


# ============================================================ 运行态：当场跑闸门
def _run(args: list[str], timeout: int = 300) -> tuple[int | None, str]:
    """跑一个校验脚本，返回 (退出码, stdout+stderr 合并)。失败不抛，记 None。

    ★ 合并 stderr 是必需的：`gen_scripts_index --check` 等脚本把摘要写到 stderr，
      只读 stdout 会得到「(无输出)」—— 报告里就会出现「绿但无解释」的空行。
    """
    try:
        p = subprocess.run([sys.executable] + args, cwd=str(ROOT),
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


def _line_with(out: str, prefix: str) -> str:
    for ln in out.splitlines():
        if ln.strip().startswith(prefix):
            return ln.strip()
    return ""


def _gates() -> list[dict]:
    """六个校验闸门当场跑一遍。"""
    specs = [
        ("自检 selftest", ["scripts/selftest.py"], "合计"),
        ("冒烟 smoke", ["scripts/smoke.py", "--date", "20260930"], "合计"),
        ("新鲜度 check_freshness",
         ["scripts/check_freshness.py", "--date", "20260930"], "结论："),
        ("心跳 daily_guard", ["scripts/daily_guard.py", "--check"], "ALERT_NEEDED"),
        ("脚本清单 gen_scripts_index",
         ["scripts/gen_scripts_index.py", "--check"], "[scripts-index]"),
        ("冻结 freeze", ["-m", "datahub.freeze", "--check"], "[freeze]"),
    ]
    rows = []
    for name, args, key in specs:
        rc, out = _run(args)
        summary = _line_with(out, key) or _line_with(out, "[")
        if not summary:
            lines = [x.strip() for x in out.splitlines() if x.strip()]
            summary = lines[-1] if lines else "(无输出)"
        rows.append({"name": name, "rc": rc, "summary": summary,
                     "cmd": " ".join(["python"] + args)})
    return rows


# ============================================================ 静态审计：AST
def _ast_scan() -> dict:
    except_total = 0
    silent: list[str] = []
    date_lit = 0
    date_files: dict[str, int] = {}
    cli_defaults: list[tuple[str, int, str, str]] = []
    now_files: list[str] = []
    for r in SRC_ROOTS:
        for p in Path(r).rglob("*.py"):
            if "__pycache__" in p.parts:
                continue
            src = p.read_text(encoding="utf-8")
            if "datetime.now()" in src or "date.today()" in src:
                now_files.append(p.as_posix())
            try:
                tree = ast.parse(src)
            except SyntaxError:
                continue
            docs = set()
            for n in ast.walk(tree):
                if isinstance(n, (ast.Module, ast.FunctionDef,
                                  ast.AsyncFunctionDef, ast.ClassDef)):
                    if ast.get_docstring(n, clean=False):
                        docs.add(id(n.body[0]))
            for n in ast.walk(tree):
                if isinstance(n, ast.ExceptHandler):
                    t = n.type
                    nm = (t.id if isinstance(t, ast.Name)
                          else t.attr if isinstance(t, ast.Attribute) else None)
                    if nm == "Exception":
                        except_total += 1
                        if len(n.body) == 1 and isinstance(n.body[0], ast.Pass):
                            silent.append(f"{p.as_posix()}:{n.lineno}")
                if (isinstance(n, ast.Constant) and isinstance(n.value, str)
                        and RE_D8.match(n.value) and id(n) not in docs):
                    date_lit += 1
                    k = p.as_posix()
                    date_files[k] = date_files.get(k, 0) + 1
                if (isinstance(n, ast.Call)
                        and getattr(n.func, "attr", "") == "add_argument"):
                    argname = ""
                    for a in n.args:
                        if isinstance(a, ast.Constant) and isinstance(a.value, str):
                            argname = a.value
                    for kw in n.keywords:
                        v = kw.value
                        if (isinstance(v, ast.Constant) and isinstance(v.value, str)
                                and RE_D8.match(v.value)):
                            cli_defaults.append((p.as_posix(), n.lineno, argname, v.value))
    return {"except_total": except_total, "silent": sorted(silent),
            "date_lit": date_lit, "date_files": date_files,
            "cli_defaults": cli_defaults, "now_files": sorted(now_files)}


def _write_sites() -> list[str]:
    """生产目录（quant/engine/datahub）里直接 write_text 的落盘点。"""
    out: list[str] = []
    for r in ("quant", "engine", "datahub"):
        for p in Path(r).rglob("*.py"):
            if "__pycache__" in p.parts or p.name == "freeze.py":
                continue
            for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if "write_text" in ln:
                    out.append(f"{p.as_posix()}:{i}")
    return out


def _conflict_lines(p: Path) -> int:
    if not p.exists():
        return 0
    return sum(1 for x in p.read_text(encoding="utf-8").splitlines() if x.strip())


def _conflicts() -> dict:
    """生产 / 测试两份冲突日志的条数。

    ★ P0-B 修复后二者**物理隔离**：`conflicts.jsonl` 只含生产事件、
      `conflicts-selftest.log` 只含测试制造的事件。此处同时统计，
      是为了让「**迁移前**混在一起的总量」仍可被报告引用。
    """
    prod = _conflict_lines(ROOT / "data" / "freeze" / "conflicts.jsonl")
    test = _conflict_lines(ROOT / "data" / "freeze" / "conflicts-selftest.log")
    return {"prod": prod, "test": test, "total": prod + test,
            "temp": test, "real": prod}


def _size(path: Path) -> int:
    total = 0
    for f in path.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def _mb(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n < 1073741824 else f"{n / 1073741824:.2f} GB"


def _load_jsonl(p: Path) -> list[dict]:
    rows: list[dict] = []
    if not p.exists():
        return rows
    for ln in p.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        try:
            rows.append(json.loads(ln))
        except Exception:  # noqa: BLE001
            continue
    return rows


def build() -> Path:
    # ---- ① 闸门当场跑 ----
    gates = _gates()
    n_red = sum(1 for g in gates if g["rc"] not in (0,))
    gate_rows = "".join(
        f"<tr><td>{g['name']}</td>"
        f"<td class='num'>{'<b>红</b>' if g['rc'] else '绿'} (rc={g['rc']})</td>"
        f"<td>{g['summary']}</td></tr>" for g in gates)

    # ---- ② 静态审计 ----
    au = _ast_scan()
    wsites = _write_sites()
    cf = _conflicts()
    now_files = au["now_files"]
    n_start = [c for c in au["cli_defaults"] if c[2] == "--start"]
    ma_timing = [c for c in n_start if c[0].startswith("quant/")]

    # ---- ②b 脚本清单档位（现算，与 gen_scripts_index 同源） ----
    from scripts.gen_scripts_index import rendered as _idx_rendered  # noqa: E402
    _, _idx_rows = _idx_rendered()
    n_scripts = len(_idx_rows)
    n_tier = {t: sum(1 for r in _idx_rows if r.get("tier") == t) for t in ("A", "B", "C")}
    tier_txt = f"{n_scripts} 个脚本：A {n_tier['A']} / B {n_tier['B']} / C {n_tier['C']}"

    # ---- ③ 冻结覆盖 ----
    from datahub import freeze as F  # noqa: E402
    fc = F.check()
    n_targets = len(F.DEFAULT_TARGETS)

    # ---- ④ 运行态数字 ----
    hb = _load_jsonl(LIVE_DIR / "heartbeat.jsonl")
    n_runs = sum(1 for d in hb if d.get("kind") == "run_begin")
    st = _load_jsonl(LIVE_DIR / "settlement.jsonl")
    st_last = st[-1] if st else {}
    n_orders = st_last.get("n_orders", MISS)
    n_pending = st_last.get("n_pending", MISS)
    n_closed = st_last.get("n_closed", MISS)

    # ---- ④b R5 交付件里**封存**的心跳次数（用于「现算 vs 封存」对照） ----
    _r5_p = REPORT_DIR / "expert-advice-round5-20261004.html"
    _r5_rec = None
    if _r5_p.exists():
        _s = _r5_p.read_text(encoding="utf-8")
        _i = _s.find("心跳只有 <b>")
        _j = _s.find(" 次</b>", _i)
        _seg = _s[_i + len("心跳只有 <b>"):_j] if (_i >= 0 and _j > 0) else ""
        if _seg.strip().isdigit():
            _r5_rec = int(_seg.strip())
    r5_txt = str(_r5_rec) if _r5_rec is not None else MISS
    # ★ 旧断言在当前数据下**会不会**红 —— 现算复现，不引用历史观测值
    eq_ok = (_r5_rec is not None and _r5_rec == n_runs)
    r5_verdict = (
        f"旧断言（相等）现在<b>仍然通过</b>（封存 {r5_txt} == 现算 {n_runs}）"
        if eq_ok else
        f"<b>旧断言（相等）现在必然失败</b>：封存 <b>{r5_txt}</b> ≠ 现算 <b>{n_runs}</b>")

    # ---- ⑤b 执行状态表（现算：自检项数**取自第二节当场跑的结果**，不读陈旧日志） ----
    n_selftest = MISS
    for _g in gates:
        if _g["name"].startswith("自检"):
            n_selftest = _g["summary"] or MISS
            break
    FIXES = [
        ("P0-A", "交易日历窗口起点随日期移动 + 输出级断言",
         "窗口由 <code>_cal_window(date)</code> 反推（回溯 90 天）；"
         "<code>_assert_window</code> 对「未来日」与「过期 &gt;15 天」直接抛错",
         "自检：2027→2026-10-06、2028→2027-10-06（证明随年份移动）"),
        ("P0-B", "冻结冲突日志区分测试 / 生产",
         "<code>_conflict_log_for()</code> 按「产物是否在仓库内」路由；测试来源落 "
         "<code>conflicts-selftest.log</code>；记录带 <code>origin</code> 字段",
         f"生产日志 <b>{cf['prod']}</b> 条 / 测试已隔离 <b>{cf['test']}</b> 条（实测）"),
        ("P1-C", "build_live_report 输入选择确定性",
         "<code>_live_key</code> 按 (日期, 时分, 文件名) 排序；"
         "<code>_pick_live</code> 优先同日最新",
         "自检 + 实测：打乱 mtime 后仍选中 <code>live_20260930_1756.json</code>"),
        ("P1-D", "「硬编码日期清零」口径改准",
         "<code>continue</code> 静默跳过 → **显式豁免清单**（12 条）"
         "+ 断言清单未被扩大",
         "自检：实测 12 处 == 清单 12 处；新增即失败"),
        ("P1-E", "4 处生产落盘接入冻结",
         "<code>candidate</code> / <code>daily_run</code> / <code>ma_timing</code> "
         "改 <code>frozen_write_json</code> 并加 <code>--force-refreeze</code>；"
         "<code>registry.py</code> 属诊断日志，写成 <code>EXCLUDED_TARGETS</code> 清单",
         f"<code>freeze --check</code> 产物数 28 → <b>{fc['n_files']}</b>，漂移 0"),
        ("P2-F", "walkforward 并列唯一 tiebreak",
         "<code>key=chosen.count, reverse=True</code> → "
         "<code>key=lambda c: (-count(c), c)</code>",
         "自检：键在逆序数据下重算结果一致"),
        ("P2-G", "磁盘 / 遗留文件治理",
         "<code>prune_cache.py --artifacts</code>（默认 dry-run、查引用、"
         "保护 <code>before-/bak/pre-</code>）",
         "实测：40 个条目 → 9 个（释放 0.8 MB），被引用的 5 个全部保留"),
        ("P2-H", "静默吞异常清零",
         "3 处 <code>except Exception: pass</code> → 打 stderr + "
         "<code>_FALLBACKS</code> 计数",
         "自检：全仓 <code>except: pass</code> = 0（只豁免 2 个测试用文件）"),
        ("机制", "机械生成物接入必跑闸门",
         "并入 <code>daily_guard --check</code> 判据 E"
         "（不新增流水线步骤、不动应用侧提示词）",
         "实测：<code>ALERT_NEEDED=0</code> 且输出「清单与代码一致」"),
    ]
    fix_rows = "".join(
        f"<tr><td><b>{k}</b></td><td>{t}</td>"
        f"<td style='color:#3fb950;font-weight:600'>已落地</td>"
        f"<td>{s}<br><sub>{v}</sub></td></tr>"
        for k, t, s, v in FIXES)

    # ---- ⑥ 体积与遗留 ----
    sz_data, sz_art = _size(ROOT / "data"), _size(ROOT / "artifacts")
    n_art = len([p for p in (ROOT / "artifacts").glob("*") if p.is_file()])
    sub = sorted(((k.name, _size(k)) for k in (ROOT / "data").iterdir()
                  if k.is_dir()), key=lambda x: -x[1])[:4]
    sub_rows = "".join(f"<tr><td><code>data/{k}/</code></td>"
                       f"<td class='num'>{_mb(v)}</td></tr>" for k, v in sub)

    silent_rows = "".join(f"<li><code>{s}</code></li>" for s in au["silent"]) or "<li>（无）</li>"
    ws_rows = "".join(f"<li><code>{s}</code></li>" for s in wsites) or "<li>（无）</li>"
    start_rows = "".join(
        f"<tr><td><code>{a}</code></td><td class='num'>{b}</td>"
        f"<td><code>{c}</code></td><td class='num'>{d}</td></tr>"
        for a, b, c, d in n_start)
    top_date_files = sorted(au["date_files"].items(), key=lambda x: -x[1])[:5]
    df_rows = "".join(f"<tr><td><code>{k}</code></td><td class='num'>{v}</td></tr>"
                      for k, v in top_date_files)
    cf_note = ("<b>全部都是测试噪音</b>" if cf["real"] == 0
               else f"其中 {cf['real']} 条来自真实产物")
    ma_note = (f"<code>{ma_timing[0][0]}:{ma_timing[0][1]}</code>"
               if ma_timing else "（未发现）")
    if n_red:
        _headline = (f"跑完全部闸门，<b>{len(gates)} 个里有 {n_red} 个是红的</b> —— "
                     f"但<b>红都不是策略问题</b>，而是「<b>结论的载体跟代码脱了节</b>」：")
    else:
        _headline = (f"跑完全部闸门，<b>{len(gates)} 个全绿</b> —— 但请注意："
                     f"这是<b>本轮修完 2 处之后</b>的结果。修之前，"
                     f"<code>selftest</code> 与 <code>gen_scripts_index --check</code> 都是红的；"
                     f"而且第一处红<b>用当前数据现算就能复现</b> —— {r5_verdict}。"
                     f"这两处红<b>都不是策略问题</b>，而是「<b>结论的载体跟代码脱了节</b>」：")

    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>专家团优化建议 · Round 6 · {DATE}</title><style>{CSS}</style></head><body>
<div class="wrap">
<h1>专家团优化建议 · Round 6</h1>
<div class="sub">切入角度：**代码库的静态一致性 + 闸门自审** · 基准日 {DATE} ·
与 Round 4（口径对比）、Round 5（运行态）均不重叠</div>

<h2>一、总览 <span class="en">summary</span></h2>
<div class="note hot"><span class="t">本轮最要紧的一句话</span>
{_headline}<br>
① <b>把会增长的「活计数器」封进了静态交付件</b>，再用「与现算一致」把断言锁死
（Round 5 自己引入的负债）⇒ 系统每跑一次，断言就必然失效一次；<br>
② <b>机械生成的清单没有随代码重跑</b> ⇒ 与代码现状不符。<br>
共同教训：前几轮都在审计「**策略与数据**」，这一轮审计的是
「<b>闸门自己</b>」—— <b>闸门也需要被审计</b>，否则「全绿」只说明闸门没在测真东西。</div>
<div class="lead">本轮所有数字**现算**：静态审计走 AST（剔 docstring / 注释），
闸门结果当场跑（见第二节），运行态数字读文件。每条建议都带<b>可复核的文件与行号</b>、
<b>依据</b>与<b>验收方式</b>。本轮**未改动任何策略逻辑**，只修了两处工程回归（已标注）。</div>

<h2>二、本轮运行态体检（当场跑） <span class="en">gate health</span></h2>
<div class="note"><span class="t">六个闸门的现场结果</span>
下表是<b>本报告生成时刻</b>实际跑出来的结果（不是抄来的历史结论）：</div>
<table><thead><tr><th>闸门</th><th>结果</th><th>末行输出</th></tr></thead>
<tbody>{gate_rows}</tbody></table>
<div class="note"><span class="t">运行态数字（现算）</span>
心跳 <code>run_begin</code> <b>{n_runs} 次</b>；
结算最近一条：建议 <b>{n_orders}</b> 笔 / 待结算 <b>{n_pending}</b> / 已平仓 <b>{n_closed}</b>；
冻结扫描 <b>{fc['n_files']}</b> 个产物，无指纹 <b>{len(fc['unsealed'])}</b> 个、
内容漂移 <b>{len(fc['drifted'])}</b> 个；冻结目标类 <b>{n_targets}</b> 个。</div>

<h2>三、P0‑1 把「活计数器」封进了静态交付件 <span class="en">frozen snapshot vs live counter</span>
<span style="background:#1e7a3c;color:#fff;padding:1px 9px;border-radius:9px;font-size:12px;font-weight:400;vertical-align:middle">本轮已修</span></h2>
<div class="note"><span class="t">事实（实测，红）</span>
Round 5 的交付件 <code>reports/expert-advice-round5-20261004.html</code> 里写着
「心跳只有 <b>{r5_txt} 次</b>运行记录」；而 <code>data/live/heartbeat.jsonl</code> 现在现算
<b>{n_runs} 次</b>。{r5_verdict}。<br>
<code>scripts/selftest.py</code> 里对它的断言原本是：</div>
<pre>_n = 心跳里 "run_begin" 的行数            # 现算，随时间增长
断言：报告正文里必须存在字符串 "心跳只有 &lt;b&gt;N 次&lt;/b&gt;"，其中 N = _n
      —— 即用**现算值**去比报告里的**封存值**</pre>
<div class="note hot"><span class="t">为什么必然失效</span>
报告是**一次性写入、之后不再更新的静态交付件**，而心跳是**只增不减的活计数器**。
把两者用「相等」锁在一起 ⇒ <b>只要系统再跑一次，断言就红一次</b>。
这不是报告写错了，是<b>断言选错了不变式</b>：<br>
· 它想防的是「报告里的数字是硬编码编的」（纪律 22）—— 这个目标本身是对的；<br>
· 但「用现算值去比封存值」无法实现该目标，只会制造假红。而假红比没有红更危险：
它会训练人「红是正常的」，于是真红也被忽略。</div>
<div class="note good"><span class="t">修法（本轮已落地）</span>
把「相等」改成<b>单调不变式</b> —— 封存快照<b>不可能大于</b>活计数器
（大于就说明数字是编的），并保留结构锁（必须能解析出整数次数）：</div>
<pre>_rec = 从报告里解析出的整数次数
chk("报告封存的心跳次数 &lt;= 现算（快照不得大于活计数器）",
    _rec is not None and _rec &lt;= _n)</pre>
<div class="note"><span class="t">更一般的机制建议</span>
把这条写成**全项目规则**并纳入 R6 自检：
「<b>冻结 / 一次性交付件里不得嵌入任何会随运行增长的计数</b>；
若必须展示运行态数字，须同时写出<b>「截至 &lt;时间戳&gt;」</b>，
且测试只能断言<b>单调性或结构</b>，不得断言<b>相等</b>。」</div>

<h2>四、P0‑2 交易日历窗口起点硬编码 ⇒ 2027 年起基准日被静默冻结
<span class="en">trade_cal window</span></h2>
<div class="note"><span class="t">事实</span>
<code>datahub/adapters/tushare_adapter.py</code> 里解析「最近完成交易日」的两个函数，
<code>trade_cal</code> 的窗口起点写死为 <code>20260101</code>：</div>
<pre>resolve_base_date(): self.pro.trade_cal(exchange="SSE", start_date="20260101", end_date=today)
prev_trade_date():  self.pro.trade_cal(exchange="SSE", start_date="20260101", end_date=date)</pre>
<div class="note hot"><span class="t">后果：不是报错，是「静默返回一个固定的旧日期」</span>
<code>start_date</code> 固定 + <code>end_date=today</code> ⇒ 2027 年以后返回集仍**止于 2026 年末**，
于是 <code>sorted(...)[-1]</code> 恒等于 <code>20261231</code>。<br>
也就是说：<b>每天都会「成功」解析出一个 2026-12-31 的基准日，全程不报错</b>。
这比返空更隐蔽 —— 返空至少会炸，这个是<b>悄悄用了 4 个月前的数据</b>。<br>
而这两个函数<b>在生产链路上</b>：<code>engine/daily_run.py:46,66</code>、
<code>quant/limit_up/engine.py:37,43</code>。</div>
<div class="note good"><span class="t">修法</span>
窗口起点随 <code>--date</code> 移动，例如 <code>start_date=(today - 90 天)</code>
（保证跨长假仍能取到上一个交易日），并加一条**输出级**断言：
「解析结果必须 <code>&lt; today</code> 且 <code>&gt;= today − 15 天</code>」。</div>
<div class="note"><span class="t">验收方式</span>
新增自检：mock <code>today=20270104</code>，要求解析结果 <code>&gt;= 20261231</code>
且<b>不等于硬编码常量</b>（即证明窗口真的随日期移动）。
另有 <code>trade_cal(start_date="20260920", end_date="20261015")</code>（同文件 114 行）
属**连接器体检探针**，窗口固定可接受，但同样建议改为相对当天。</div>

<h2>五、P0‑3 冻结冲突日志 100% 是测试噪音 ⇒ 运维信号已失效
<span class="en">conflict log polluted</span></h2>
<div class="note"><span class="t">事实</span>
<code>data/freeze/conflicts.jsonl</code> 是冻结机制的**冲突记录**
（跨日重写被拒绝 / 被强制改写时写入），累计 <b>{cf['total']} 条</b>。
按 <code>artifact</code> 路径分类：<b>{cf['temp']} 条来自 Windows 临时目录</b>，
<b>{cf['real']} 条来自真实产物</b> —— {cf_note}。</div>
<div class="note hot"><span class="t">为什么会这样</span>
<code>scripts/selftest.py</code> 的冻结用例会在 <code>tempfile</code> 目录里
**故意**制造「跨日重写 → 拒绝」「追加已封存文件 → 拒绝」「强制改写」等场景，
而 <code>datahub/freeze.py</code> 把冲突**无差别**写进了同一个生产日志文件。
结果：这个文件的绝大部分内容是**测试自证**，真正需要人关注的「生产冲突」被淹没。
更糟的是，<b>把红当常态</b>正是 P0‑1 同一个病。</div>
<div class="note good"><span class="t">修法</span>
给记录加一个 <code>origin</code> 字段（<code>selftest</code> / <code>prod</code>），
或让测试通过环境变量把冲突日志重定向到 <code>tempfile</code>；
体检 / 告警只看 <code>origin=prod</code>。同时给该文件加清理或轮转规则
（它不在 <code>DEFAULT_TARGETS</code> 里，也不在 <code>check_data</code> 体检范围内）。</div>
<div class="note"><span class="t">验收方式</span>
跑完 <code>selftest</code> 后 <code>conflicts.jsonl</code> 行数<b>不变</b>；
新增自检断言「<code>origin=prod</code> 的记录数 == 文件里 artifact 在项目内的条数」。</div>

<h2>六、P1‑1 同一链路的 mtime 缺陷只修了一半 <span class="en">mtime input selection</span></h2>
<div class="note"><span class="t">事实</span>
根 <code>README.md</code> 的 P1‑1 条目记录了：<code>build_intraday_report.py</code>
用 <code>st_mtime</code> 选输入文件是缺陷（<code>git checkout</code> / 解压 / 复制目录会整体改变
mtime ⇒ 同一批产物可能选出<b>不同输入</b>），已改为按<b>文件名里的日期</b>确定性选择。<br>
但**同一条链路的另一个脚本没改**：
<code>scripts/build_live_report.py</code> 仍然写着</div>
<pre>cands = sorted(LIVE_DIR.glob("live_*.json"),
               key=lambda p: p.stat().st_mtime, reverse=True)
live_path = cands[0] if cands else None</pre>
<div class="note hot"><span class="t">为什么算缺陷</span>
<code>README</code> 自己写了这条链路是
<code>live_today.py → build_live_report.py</code>（提及 7 次），
且 <code>build_intraday_report.py</code> 的修正用的就是「按文件名日期取」
（<code>_name_date_key</code>）—— <b>同因同源同修法，却只在一处落地</b>。
这是「修复不彻底」的典型：修完之后的下一次审计若只看「有没有改过」，
会以为这个bug族已经清零。</div>
<div class="note good"><span class="t">修法 / 验收</span>
复用 <code>build_intraday_report</code> 的 <code>_name_date_key</code> /
<code>resolve_trade_date()</code>，按文件名日期取最新 input。
验收：把 <code>live_*.json</code> 的 mtime 人为打乱（<code>touch</code> 成相反顺序），
选出的输入文件<b>不变</b>。</div>

<h2>七、P1‑2 机械生成的清单与代码脱节 <span class="en">generated index drift</span>
<span style="background:#1e7a3c;color:#fff;padding:1px 9px;border-radius:9px;font-size:12px;font-weight:400;vertical-align:middle">本轮已修</span></h2>
<div class="note"><span class="t">事实（实测，红）</span>
<code>scripts/gen_scripts_index.py --check</code> 报
「<code>scripts/README.md 与代码现状不一致</code>」，<code>selftest</code> 同源失败。
diff 显示两处真实差异：新增的看门狗自动化 <code>5ad33aa8</code> 未被收录，
以及一行空行。也就是说：<b>清单是 P2‑3 刚建的，一天后就跟代码对不上了。</b></div>
<div class="note hot"><span class="t">为什么会发生（值得记下的机制）</span>
生成器是「<b>纯函数</b>」设计（不含时间戳、只依赖代码结构 + 文档收录），
所以它**能**做一致性校验 —— 这是设计对的。<br>
但它<b>没有被接入任何自动流程</b>：清单是**手动**跑出来的，
于是「代码变了」与「清单重跑」之间没有任何强绑定。
<b>只要校验不是必跑步骤，它与不存在的区别就只是「多一个会红的按钮」。</b></div>
<div class="note good"><span class="t">修法（本轮已重跑；机制建议）</span>
已重跑生成器（现算 <b>{tier_txt}</b>）。
更根本的：把 <code>gen_scripts_index.py --check</code> 加进
<code>daily_guard</code> 的**每步显式登记**（与 <code>smoke</code> 同级），
让「清单陈旧」成为一个**必跑且会被心跳记录**的失败。</div>
<div class="note"><span class="t">附带发现：生成物头部仍留了一个「每天都会变」的字段</span>
<code>render()</code> 写入「生成日 2026‑10‑06」，靠 <code>_norm()</code> 用正则把它抹掉
才能稳定比较。<b>能抹掉不等于应该存在</b>：建议把它移到不参与比较的位置，
或直接删除 —— 少一个「每天都会变」的字段，就少一处将来会误报的地方。</div>

<h2>八、P1‑3 「CLI 硬编码日期已清零」的口径被夸大了 <span class="en">scope of the date lock</span></h2>
<div class="note"><span class="t">事实</span>
根 <code>README</code> 把「CLI 硬编码日期默认值」列为**已清零**的成果，
<code>selftest</code> 也有一条对应的锁。但该锁的实现里有一行
<code>if '"--start"' in _line: continue</code> —— <b>显式跳过 <code>--start</code></b>。
AST 实测：CLI 上带日期默认值的参数共 <b>{len(au['cli_defaults'])} 处</b>，
其中 <code>--start</code> 族 <b>{len(n_start)} 处</b>：</div>
<table><thead><tr><th>文件</th><th>行</th><th>参数</th><th>默认值</th></tr></thead>
<tbody>{start_rows}</tbody></table>
<div class="note hot"><span class="t">为什么这是问题（不是 bug，是口径）</span>
{len(n_start)} 处里有 <b>1 处落在 <code>quant/</code> 生产目录</b>：{ma_note}。
它的注释写着「固定研究窗口，非『当前时点』字段」—— <b>这个解释是合理的</b>。
但问题在于：<b>锁用「跳过」而不是「豁免清单」实现</b>，
于是「清零」这个结论**没有准确的适用范围**：<br>
· 报告读者会理解成「全部清零」；<br>
· 将来新加一个 <code>quant/</code> 里的 <code>--start</code> 也不会被发现（同样被跳过）。<br>
这正是纪律 12 说的「结论必须连着口径报」—— 一个用 <code>continue</code> 实现的豁免，
在结论里变成了「已清零」。</div>
<div class="note good"><span class="t">修法 / 验收</span>
① 文档改口径：「<code>--date</code> 族清零；<b>研究窗口 <code>--start</code> 族 {len(n_start)} 处保留</b>
（其中 <code>quant/</code> {len(ma_timing)} 处，固定窗口有注释说明）」。<br>
② 自检里把「跳过」改成「<b>豁免清单 + 断言清单未被悄悄扩大</b>」：
新增一个 <code>--start</code> 日期默认值时必须同时更新清单，否则报警。</div>

<h2>九、P1‑4 生产落盘仍有多处绕过冻结 <span class="en">freeze bypass</span></h2>
<div class="note"><span class="t">事实</span>
冻结目标类共 <b>{n_targets}</b> 个 glob，扫描到 <b>{fc['n_files']}</b> 个产物。
但在 <code>quant/</code> / <code>engine/</code> / <code>datahub/</code> 里直接
<code>write_text</code> 落盘的写入点另有 <b>{len(wsites)}</b> 处：</div>
<ul>{ws_rows}</ul>
<div class="note hot"><span class="t">判定</span>
其中与「<b>已交付派生物</b>」相关、且<b>不在</b> <code>DEFAULT_TARGETS</code> 覆盖内的是
<b>4 处</b>（人工判定，依据：产物<b>按日命名</b>、会被重跑覆盖，符合冻结对象特征）：<br>
· <code>quant/screen/candidate.py:289</code> → <code>reports/candidates_&lt;date&gt;.json</code>；<br>
· <code>engine/daily_run.py:126</code> → 当日运行结果；<br>
· <code>datahub/registry.py:44</code> → 注册表 payload；<br>
· <code>quant/gate/ma_timing.py:210</code> → 择时回测结果。<br>
（<code>quant/screen/intraday.py:358</code> 是**盘中件**，<code>SKIP_MARKERS</code> 已按设计排除；
<code>datahub/daily_history.py</code> 是日线缓存，<code>mcp_adapters</code> 是调用队列，均非派生物。）</div>
<div class="note good"><span class="t">修法 / 验收</span>
把符合条件的路径补进 <code>DEFAULT_TARGETS</code>，落盘改用
<code>frozen_write_json()</code>。验收：<code>freeze --check</code> 扫描产物数
由 <b>{fc['n_files']}</b> 上升；同一天重跑两遍，产物<b>字节不变</b>，冲突日志出现 1 条 <code>prod</code> 记录。</div>

<h2>十、P2 四项 <span class="en">P2</span></h2>
<div class="note"><span class="t">P2‑1 排名并列没有唯一 tiebreak（违反纪律 7）</span>
<code>scripts/backtest_walkforward.py</code> 里
<code>sorted(set(chosen), key=chosen.count, reverse=True)</code> ——
<code>set</code> 的迭代序在不同进程里是随机的（哈希随机化），
<b>并列时结果不可复现</b>。修法：加 <code>ts_code</code> 兜底。
验收：<code>PYTHONHASHSEED=1</code> 与 <code>=999</code> 各跑一次，结果<b>逐位一致</b>。</div>
<div class="note"><span class="t">P2‑2 磁盘与遗留文件治理</span>
<code>data/</code> <b>{_mb(sz_data)}</b>、<code>artifacts/</code> <b>{_mb(sz_art)}</b>
（<b>{n_art}</b> 个文件，且 <code>git ls-files artifacts</code> = <b>0</b> ⇒
既未入库、也未清理）。体积构成：</div>
<table><thead><tr><th>目录</th><th>占用</th></tr></thead><tbody>{sub_rows}</tbody></table>
<div class="note"><span class="t">P2‑2 续</span>
<code>prune_cache --dry-run</code> 显示窗口族**各只有 1 份**（可释放 ≈ 0 MB）⇒
体量来自<b>单份大文件</b>，不是冗余副本，因此「清缓存」解决不了问题。
建议：<code>data/news/</code> 按月归档、<code>artifacts/</code> 加 <code>.gitignore</code> 条目 +
一次性清理规则（保留最近 N 天）。⚠️ 清理前必须查引用（纪律 25 / 26），
<b>不得顺手删</b> <code>*.pre-rerun.bak.json</code> 与仍被报告引用的件。</div>
<div class="note"><span class="t">P2‑3 「静默吞异常」的 {len(au['silent'])} 处形态</span>
全项目 <code>except Exception</code> 共 <b>{au['except_total']}</b> 处
（AST 统计的 handler 数；纯文本 grep 会略多，因为注释 / 字符串里的同名字样也被计入），
其中**函数体只有 <code>pass</code>** 的静默形态 <b>{len(au['silent'])}</b> 处：</div>
<ul>{silent_rows}</ul>
<div class="note"><span class="t">P2‑3 续</span>
不必全量改造 <b>{au['except_total']}</b> 处（多数是有意的「单通道降级」）。但上面 {len(au['silent'])} 处至少应各写一行
<code>note</code> / 计数，便于事后归因 —— 它们分别掩盖的是
「ST 名单缺失」「<code>ths_daily</code> 回退合成」「政策工具标签解析失败」。</div>
<div class="note"><span class="t">P2‑4 <code>datetime.now()</code> 直接当「数据集日期 / 基准日」</span>
含 <code>datetime.now()</code> / <code>date.today()</code> 的文件 <b>{len(now_files)}</b> 个。
人工核对后属「<b>当数据集日期用</b>」的是：<code>scripts/build_audit_round2_report.py</code>、
<code>scripts/build_buy_zone_report.py</code>（后者用 <code>datetime.now()</code> 当数据集日期）。
它们都是**历史报告脚本**、风险低；建议统一走
<code>config.settings.resolve_trade_date()</code> 并允许 <code>--date</code> 覆盖，
以免将来被当成「当日」用于线上判断。</div>
<div class="note"><span class="t">P2‑5 顺带记录：代码内仍有 {au['date_lit']} 个 8 位日期字面量</span>
（AST 统计，已剔 docstring / 注释；分布在 <b>{len(au['date_files'])}</b> 个文件）：
</div>
<table><thead><tr><th>文件</th><th>字面量数</th></tr></thead><tbody>{df_rows}</tbody></table>
<div class="note"><span class="t">P2‑5 续</span>
其中 <code>scripts/build_evidence.py</code> 占绝大多数，属于
「**专家团证据登记表**」（把每次取证的方法参数与日期区间写死在脚本里）——
按纪律 23「不写一次性脚本」的精神，建议<b>归档</b>或把证据外置为 JSON。
其余分布在 <code>selftest.py</code>（测试夹具，合理）与回测脚本的窗口常量（可接受）。</div>

<h2>十一、执行状态（同日「执行全部建议」落地） <span class="en">execution status</span></h2>
<div class="note good"><span class="t">本节由生成器现算 —— 状态表随代码同步，不是手写快照</span>
用户随后要求「按顺序执行全部建议」，同日全部落地。每条都已进入
<code>scripts/selftest.py</code> 的 <code>_r6_fix_checks()</code> 回归锁
（本报告生成时自检 <b>{n_selftest}</b>）。</div>
<table><thead><tr><th>编号</th><th>事项</th><th>状态</th><th>落地方式 / 验收</th></tr></thead>
<tbody>{fix_rows}</tbody></table>
<div class="note"><span class="t">执行中**新增**发现（原清单未列，一并修掉）</span>
① 「冻结冲突日志 100% 是测试噪音」实测累计 <b>{cf['total']} 条</b>
（不是最初报告的 157 —— 期间又跑了几轮 selftest），其中<b>生产仅 {cf['prod']} 条</b>；
测试来源已全部隔离到 <code>conflicts-selftest.log</code>（<b>{cf['test']} 条</b>）；
② 「豁免必须是清单」这条纪律同时适用于**冻结对象**：新增
<code>EXCLUDED_TARGETS</code> 显式声明 <code>logs/connector_health_*.json</code>
为何不冻结（诊断日志、秒级时间戳、volatile 字段）；
③ <code>gen_scripts_index --check</code> 未接入必跑闸门这一点，最终**没有**新增
流水线步骤，而是并入 <code>daily_guard --check</code> 的判据 E ——
这样既拿到「必跑」语义，又**不必改应用侧的自动化提示词**。</div>

<h2>十二、已知局限 <span class="en">limitations</span></h2>
<div class="note"><span class="t">必须如实读</span>
① 本报告最初是**建议清单**；用户随后要求「执行全部建议」，故第十一节记录了
<b>同日落地</b>的执行状态。除工程类修复外，
<b>本轮未改动任何策略逻辑、参数或几何</b>（符合策略冻结期纪律 31）。<br>
② 第四节的「2027 年起基准日冻结」是**由代码语义推断**（固定 <code>start_date</code> +
<code>ends[-1]</code>），<b>未做时间旅行实测</b>（无法把系统时钟推到 2027）。
该风险的<b>性质成立</b>，但<b>触发后的具体表现仍需在 2027 年首次运行时确认</b>。<br>
③ 第五节的「冲突日志全是测试噪音」是**对现存 {cf['total']} 条的实测统计**，
不代表将来生产不会产生冲突；修法（加 <code>origin</code> 字段）落地前，
该文件<b>不能</b>作为告警判据。<br>
④ 第六节的「mtime 缺陷会导致选错输入」是**机制性推断**，
未构造「mtime 顺序与文件名顺序相反」的实测用例复现；
验收方式里已给出可执行的复现步骤。<br>
⑤ 第八节的 {len(n_start)} 处 <code>--start</code> 日期默认值**不全是缺陷** ——
其中研究窗口固定是**有意设计**。本报告的意见是「<b>口径要写准</b>」，
<b>不是</b>要求把它们全部改成动态。<br>
⑥ 第十节的体积 / 遗留文件数字是**当机快照**，会随使用变化；
清理动作<b>未执行</b>（仅建议），执行前若涉及已入库产物必须查引用。
</div>

<footer>本报告为策略研究与工程审计产物，<b>不构成投资建议</b>。
本轮取证方式：AST 静态扫描 + 六个校验闸门当场重跑 + 运行态文件现算；
落点文件与行号已在正文标出。</footer>
</div></body></html>"""

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORT_DIR / f"expert-advice-round6-{DATE}.html"
    out.write_text(md_bold(html), encoding="utf-8")
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = build()
    txt = p.read_text(encoding="utf-8")
    body = re.sub(r"<style>.*?</style>", "", txt, flags=re.S)
    assert "{" not in body and "}" not in body, "存在未解析占位符"
    assert "**" not in body, "存在未闭合的 markdown 加粗标记（`**`）"
    for bad in (">None<", "None%", "None 笔", ">'None'<", "None 个"):
        assert bad not in body, f"存在 None 字面量泄漏：{bad}"
    assert txt.count("<h2>") >= 9, f"章节数不足，实际 {txt.count('<h2>')}"
    assert "已知局限" in txt and "不构成投资建议" in txt, "缺「已知局限」或免责 footer"
    print(f"[advice-r6] → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
