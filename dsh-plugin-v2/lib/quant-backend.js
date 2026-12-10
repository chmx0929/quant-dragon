/**
 * 龙头量化 · 每日选股 — DSH host half.
 *
 * 只读地把 quant-dragon 的本地产物（data/ 与 reports/ 下的 JSON）整理成
 * 一个 /api/quantdragon/* 接口，供同源浏览器面板渲染。它**不联网、不下单、
 * 不改任何文件**；所有数据都来自本机仓库。
 *
 * 路由（只监听回环，由 DSH webServer 承载）：
 *   GET /api/quantdragon/health    -> { ok, root, version, now }
 *   GET /api/quantdragon/summary   -> 面板所需的全部数据（可选 ?date=YYYYMMDD）
 *   GET /api/quantdragon/playbook  -> 当天计划书 HTML（?date=YYYYMMDD）
 *
 * 静态安装：见 package.json 的 dsh.bundle.patch 与 scripts/install.mjs。
 */
import { spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve, sep } from "node:path";

/** Stable Cordis plugin name (also the Loader row name). */
const name = "quant-dragon";

/** webServer must exist before routes can mount. */
const inject = ["webServer"];

/** 默认仓库根；可用 QUANT_DRAGON_ROOT 或插件 config.root 覆盖。 */
const DEFAULT_ROOT = "E:/quant-dragon";

/** 运行日志只回最近 N 条。 */
const MAX_RUNS = 15;

/** 策略快照（scripts/export_strategy.py 生成，供「策略」Tab 与 quant_dragon_daily 使用）。 */
const STRATEGY_REL = "data/strategy/current.json";

const P = {
  health: "/api/quantdragon/health",
  summary: "/api/quantdragon/summary",
  playbook: "/api/quantdragon/playbook",
  backtest: "/api/quantdragon/backtest",
  signalBacktest: "/api/quantdragon/backtest-signal",
  strategyParse: "/api/quantdragon/strategy/parse",
  screen: "/api/quantdragon/screen",
  labScreen: "/api/quantdragon/lab/screen",
  labBacktest: "/api/quantdragon/lab/backtest",
  // 诊断用：确认 client-modules 是否把本包的浏览器半编进了 boot 图。
  // 只回公开的 entry / rev / clientPath，不含用户数据。
  clientGraph: "/api/quantdragon/client-graph",
};

/** 包版本（/health 回带，确认浏览器加载的是哪一版）。 */
function version() {
  try {
    const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
    return String(pkg.version || "");
  } catch {
    return "";
  }
}


const V7_PY = process.env.QUANT_DRAGON_PY || "E:/anaconda3/python.exe";

/** 最新的行情缓存（marketx_20220104_YYYYMMDD.pkl）→ { rel, end }；回测默认跑最新一天。 */
function latestMarketx() {
  const base = resolve(String(process.env.QUANT_DRAGON_ROOT || DEFAULT_ROOT));
  const dir = join(base, "data", "backtest", "cache");
  try {
    const files = readdirSync(dir).filter((x) => /^marketx_20220104_\d{8}\.pkl$/.test(x)).sort();
    if (files.length > 0) {
      const f = files[files.length - 1];
      return { rel: "data/backtest/cache/" + f, end: f.replace(/^marketx_20220104_/, "").replace(/\.pkl$/, "") };
    }
  } catch {}
  return { rel: "data/backtest/cache/marketx_20220104_20261203.pkl", end: "20261203" };
}
function labScreenArgs(b, funnelOut) {
  const a = [];
  if (b.ma_period) a.push("--ma-period", String(b.ma_period));
  if (b.pct_min !== undefined) a.push("--pct-b", String(b.pct_min));
  if (b.pct_max !== undefined) a.push("--pct-max", String(b.pct_max));
  if (b.vol_ratio_min !== undefined) a.push("--vol-b", String(b.vol_ratio_min));
  if (b.mkt_max_yi !== undefined) a.push("--max-mv", String(b.mkt_max_yi));
  if (b.amt_min_wan !== undefined) a.push("--min-amt", String(Number(b.amt_min_wan) * 1e4));
  if (b.sector_gate_pct !== undefined) a.push("--min-sec-ret5", String(b.sector_gate_pct));
  if (b.max_pick !== undefined) a.push("--max-pos", String(b.max_pick));
  // 与回测同一组方向开关：ETF 多头排列 / 概念多头（pick_v7 支持同名 flag）。
  if (b.align !== undefined) a.push("--align-mode", b.align ? "1" : "0");
  if (b.concept !== undefined) a.push("--concept-mode", b.concept ? "1" : "0");
  // 与当前主系统 v7 对齐：排序 insec / 板块排序 / 尾盘过滤 / 二次上车 / MA28 前提
  if (b.rank !== undefined && b.rank !== "") a.push("--rank", String(b.rank));
  if (b.sector_rank !== undefined && b.sector_rank !== "") a.push("--sector-rank", String(b.sector_rank));
  if (b.tail30_max !== undefined && b.tail30_max !== "") a.push("--tail30-max", String(Number(b.tail30_max)));
  if (b.second_entry_days !== undefined) a.push("--second-entry-days", String(Number(b.second_entry_days) || 0));
  if (b.entry_ma28 !== undefined) a.push("--entry-ma28", b.entry_ma28 ? "1" : "0");
  if (b.top_sector !== undefined) a.push("--top-sector", String(Number(b.top_sector) || 0));
  // 市场范围：板块开关 / ST / 次新股（config/v7.py 的 BOARD_PREFIXES 单一源）。
  if (b.exclude_st !== undefined) a.push("--exclude-st", b.exclude_st ? "1" : "0");
  if (b.exclude_kcb !== undefined) a.push("--exclude-kcb", b.exclude_kcb ? "1" : "0");
  if (b.exclude_cyb !== undefined) a.push("--exclude-cyb", b.exclude_cyb ? "1" : "0");
  if (b.exclude_bj !== undefined) a.push("--exclude-bj", b.exclude_bj ? "1" : "0");
  if (b.min_list_days) a.push("--min-list-days", String(b.min_list_days));
  if (b.market_amt_min_yi) a.push("--market-amt-min-yi", String(b.market_amt_min_yi));
  // 大盘闸门均线周期：0 = 不看大盘（pick_v7 默认 0 是为了不影响生产链路，面板显式传值）。
  if (b.market_ma !== undefined) a.push("--market-ma", String(Number(b.market_ma) || 0));
  // 个股层：换手率区间 + 最小赔率（赔率口径与回测 --min-rr 一致）
  if (b.turn_min !== undefined && b.turn_min !== "") a.push("--turn-min", String(Number(b.turn_min)));
  if (b.turn_max !== undefined && b.turn_max !== "") a.push("--turn-max", String(Number(b.turn_max)));
  if (b.min_rr !== undefined && b.min_rr !== "" && Number(b.min_rr) > 0) a.push("--min-rr", String(Number(b.min_rr)));
  if (b.as_of) a.push("--end", String(b.as_of));
  // 漏斗诊断：只写临时文件，路由返回前压缩成计数后删掉（不把逐票代码清单塞给浏览器）。
  if (funnelOut) a.push("--funnel-out", funnelOut);
  return a;
}
function labBacktestArgs(b) {
  // 大盘闸门：均线周期可填（0 = 不看大盘）；周期 0 或面板显式关闭时，整条闸门 all-off。
  const mma = b.market_ma === undefined ? 7 : (Number(b.market_ma) || 0);
  const gateOn = mma > 0 && !(b.market_gate === "off" || b.market_gate === false);
  const mk = latestMarketx();
  const a = ["--cache", mk.rel, "--end", String(b.end || mk.end),
    "--types", "B", "--pct-max", String(b.pct_max || 99), "--stop-loss", "0",
    "--entry-ma28", b.entry_ma28 === false ? "0" : "1", "--align-mode", String(b.align ? 1 : 0),
    // 市场范围：--st-pit 是回测侧的 ST 开关（PIT 名称表），板块前缀走 config。
    "--st-pit", b.exclude_st === false || b.exclude_st === 0 ? "0" : "1",
    "--exclude-kcb", b.exclude_kcb === false || b.exclude_kcb === 0 ? "0" : "1",
    "--exclude-cyb", b.exclude_cyb === false || b.exclude_cyb === 0 ? "0" : "1",
    "--exclude-bj", b.exclude_bj === false || b.exclude_bj === 0 ? "0" : "1",
    "--min-list-days", String(Number(b.min_list_days) || 0),
    "--market-amt-min-yi", String(Number(b.market_amt_min_yi) || 0),
    "--concept-mode", String(b.concept ? 1 : 0), "--concept-pool", String(b.concept_pool || "ge50"),
    "--rank", String(b.rank || "insec"), "--sector-rank", String(b.sector_rank || "ret5"),
    "--tail30-max", String(b.tail30_max === undefined || b.tail30_max === "" ? 0.5 : Number(b.tail30_max)),
    "--second-entry-days", String(Number(b.second_entry_days) || 0),
    "--cost", "0", "--max-pos", String(b.max_pick || 1),
    "--max-mv", String(b.mkt_max_yi || 800),
    // 实验面板用「万元」，topdown_v9 的 --min-amt 用「元」。
    // 直接透传 5000 等于把 5000 万的门槛变成 5000 元，等于没筛（2026-12-02 修）。
    "--min-amt", String(Number(b.amt_min_wan || 5000) * 1e4),
    "--min-sec-ret5", String(b.sector_gate_pct === undefined ? 1 : b.sector_gate_pct),
    "--market-gate", gateOn ? "on" : "all-off",
    "--market-ma", String(mma),
    "--pct-b", String(b.pct_min || 6), "--vol-b", String(b.vol_ratio_min || 1.2),
    "--out", "reports/_lab_bt.json"];
  // 个股层：换手率区间 + 最小赔率（回测原生支持，默认 -1 / 1e9 / 0 = 不限）
  if (b.turn_min !== undefined && b.turn_min !== "") a.push("--turn-min", String(Number(b.turn_min)));
  if (b.turn_max !== undefined && b.turn_max !== "") a.push("--turn-max", String(Number(b.turn_max)));
  if (b.min_rr !== undefined && b.min_rr !== "" && Number(b.min_rr) > 0) a.push("--min-rr", String(Number(b.min_rr)));
  return a;
}
/** 实验技术信号 key（与 lib/lab/tech.py 的 SIGNAL_LABELS 一致）。 */
const TECH_KEYS = new Set(["macdGold", "kdjGold", "rsiOversold", "aboveMa60", "volumeSurge", "newHigh60", "upStreak", "bollBreak"]);

/** 进阶参数白名单：只允许已实现、取值受控的 flag（防止任意参数注入）。 */
const LAB_CHOICES = {
  entry_mode: ["breakout", "support", "pullback"],
  breakout_mode: ["ma7", "high20", "high60"],
  rank: ["insec", "sector", "gain", "conc", "resonance", "volume", "share", "etfscore", "rel", "turn"],
  sector_rank: ["ret5", "ret1", "trend"],
  exit_mode: ["all", "loose"],
  rr_veto: ["candidate", "order"],
  concept_pool: ["all", "ge50", "turn50", "bull30", "top60"],
  bear_mode: ["div", "bull", "both"],
};
const LAB_NUM = {
  exit_ma56: [-1, 1],
  exit_false_break: [0, 5],
  exit_resistance: [0, 5],
  exit_resistance_buf: [0, 10],
  etf_score: [0, 1],
  min_resonance: [0, 10],
  min_share_chg: [-99, 100],
  max_per_sec: [1, 20],
  market_buf: [0, 10],
  market_ma28: [0, 1],
  tail30_max: [-1, 5],
  second_entry_days: [0, 20],
  entry_ma28: [0, 1],
  top_sector: [0, 20],
  min_sec_ret5: [-99, 50],
};

/** 插件实验参数：技术信号（选股+回测）+ 进阶回测参数（仅回测）。 */
function extraLabArgs(b, isBT) {
  const a = [];
  const tech = Array.isArray(b.tech) ? b.tech.filter((k) => TECH_KEYS.has(k)) : [];
  if (tech.length > 0) a.push("--tech", tech.join(","));
  if (!isBT) return a;
  const lab = b.lab !== null && typeof b.lab === "object" ? b.lab : {};
  for (const [key, choices] of Object.entries(LAB_CHOICES)) {
    const v = lab[key];
    if (typeof v === "string" && choices.includes(v)) a.push("--" + key.replace(/_/g, "-"), v);
  }
  for (const [key, [lo, hi]] of Object.entries(LAB_NUM)) {
    const raw = lab[key];
    if (raw === void 0 || raw === "") continue;
    const v = Number(raw);
    if (Number.isFinite(v) && v >= lo && v <= hi) a.push("--" + key.replace(/_/g, "-"), String(v));
  }
  return a;
}

function runLabPy(root, script, args, timeoutMs) {
  return new Promise(function (resolve, reject) {
    // ★ stdout 必须是 UTF-8：Windows 的 Python 默认按 ANSI 代码页（cp936）写管道，
    //   中文 JSON 到 Node 这边会变成 U+FFFD（界面上的 ���）——2026-12-02 修。
    const child = spawn(V7_PY || "E:/anaconda3/python.exe", [join(root, script)].concat(args), {
      cwd: root,
      windowsHide: true,
      env: Object.assign({}, process.env, { PYTHONIOENCODING: "utf-8", PYTHONUTF8: "1" }),
    });
    let out = "", err = "";
    const t = setTimeout(function () {
      try { child.kill(); } catch (e) {}
      reject(new Error("运行超时（" + Math.round(timeoutMs / 1000) + " 秒），已终止"));
    }, timeoutMs);
    child.stdout.on("data", function (d) { out += String(d); });
    child.stderr.on("data", function (d) { err += String(d); });
    // 错误文案带中文：前端 describeError 只原样透出中文，英文会被换成通用兜底。
    child.on("error", function (e) {
      clearTimeout(t);
      reject(new Error("无法启动 Python（" + V7_PY + "）：" + String((e && e.message) || e)));
    });
    child.on("close", function (c) { clearTimeout(t); if (c === 0) resolve(out); else reject(new Error((err || out).slice(-500))); });
  });
}

/** 把 --funnel-out 的逐票漏斗压成「每层剔除/剩余」计数（逐票清单太大，不给浏览器）。 */
function compactFunnel(path) {
  try {
    const doc = JSON.parse(readFileSync(path, "utf8"));
    return {
      date: doc.date || "",
      market: doc.market || "",
      universe: doc.universe || 0,
      stages: (doc.stages || []).map((s) => ({ stage: s.stage, label: s.label, cut: s.cut, remain: s.remain })),
      survivors: (doc.survivors || []).length,
    };
  } catch {
    return null;
  }
}

/** 读 JSON；文件缺失/损坏返回 fallback（面板必须能在缺产物时照常打开）。 */
function readJson(path, fallback) {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return fallback;
  }
}

function readText(path) {
  try {
    return readFileSync(path, "utf8");
  } catch {
    return "";
  }
}

/** YYYYMMDD（只接受 8 位数字；不接受路径/通配/..）。 */
function isDate(value) {
  return typeof value === "string" && /^\d{8}$/.test(value);
}

/** data/live/pick_<date>_<hhmm>.json 清单，按 (date, hhmm) 升序。 */
function pickFiles(root) {
  const dir = join(root, "data", "live");
  let names = [];
  try {
    names = readdirSync(dir);
  } catch {
    return [];
  }
  return names
    .filter((n) => /^pick_\d{8}_\d{4}\.json$/.test(n))
    .map((n) => {
      const path = join(dir, n);
      let mtime = 0;
      try {
        mtime = statSync(path).mtimeMs;
      } catch {
        mtime = 0;
      }
      return { name: n, date: n.slice(5, 13), hhmm: n.slice(14, 18), path, mtime };
    })
    // ★ 2026-11-16：原按 (date+hhmm) 字符串排序，跨日会错 ——
    //   昨 22:29 的盘后复核产物（hhmm 2229）会压过今早 08:05 的盘前首推（hhmm 0807），
    //   面板于是显示「昨天的复核版」。文件名不含运行日期，只能按写入时间排；
    //   同时保留 (date,hhmm) 作为同 mtime 的兜底。
    .sort((a, b) => (a.mtime - b.mtime) || (a.date + a.hhmm).localeCompare(b.date + b.hhmm));
}

/** 指定日期的最后一份；不指定则全仓最后一份。 */
function latestPick(root, date) {
  const all = pickFiles(root);
  const rows = date ? all.filter((x) => x.date === date) : all;
  return rows.length ? rows[rows.length - 1] : null;
}

/** 把 orders 行裁成面板真正要显示的字段（避免把几 MB 原始产物塞给浏览器）。 */
function slimOrder(r) {
  return {
    ts_code: r.ts_code,
    name: r.name,
    theme: r.theme,
    stage: r.theme_stage || r.stage_cn || "",
    route: r.confirm_route || r.route || "",
    buy_low: r.buy_low,
    buy_high: r.buy_high,
    stop_loss: r.stop_loss,
    stop_price: r.stop_price,
    entry: r.entry,
    hold_days: r.hold_days,
    w_target_pct: r.w_target_pct,
    excess_score: r.excess_score,
    risk_pct: r.risk_pct,
    reward_pct: r.reward_pct,
    theme_hits: r.theme_hits,
    themes_all: r.themes_all,
    news_strong: r.news_strong,
    news_count: r.news_count,
  };
}

/** 台账统计：胜率 / 均笔 / 盈亏比 / 复利净值 / 回撤。 */
function trackStats(track) {
  const positions = Array.isArray(track.positions) ? track.positions : [];
  const closed = Array.isArray(track.closed) ? track.closed : [];
  const nets = closed
    .map((x) => Number(x.net ?? x.float_ret ?? 0))
    .filter((x) => Number.isFinite(x));
  const wins = nets.filter((x) => x > 0).length;
  const gains = nets.filter((x) => x > 0).reduce((a, b) => a + b, 0);
  const losses = -nets.filter((x) => x < 0).reduce((a, b) => a + b, 0);
  let equity = 1;
  let peak = 1;
  let mdd = 0;
  for (const n of nets) {
    equity *= 1 + n;
    peak = Math.max(peak, equity);
    mdd = Math.min(mdd, equity / peak - 1);
  }
  return {
    n_positions: positions.length,
    n_closed: closed.length,
    win_rate_pct: nets.length ? round((wins / nets.length) * 100, 1) : null,
    mean_net_pct: nets.length ? round((nets.reduce((a, b) => a + b, 0) / nets.length) * 100, 2) : null,
    profit_factor: losses > 0 ? round(gains / losses, 2) : null,
    cum_net_pct: round((equity - 1) * 100, 2),
    mdd_pct: round(mdd * 100, 2),
    last_exit_date: closed.length
      ? String(closed[closed.length - 1].exit_date || closed[closed.length - 1].day || "")
      : "",
    positions: positions.slice(-12).reverse().map((x) => ({
      code: x.code,
      name: x.name,
      theme: x.theme,
      entry_date: x.entry_date || x.day,
      entry: x.entry,
      last: x.last,
      last_date: x.last_date,
      float_ret_pct: round(Number(x.float_ret || 0) * 100, 2),
      held: x.held,
      sl: x.sl,
    })),
    closed: closed.slice(-12).reverse().map((x) => ({
      code: x.code,
      name: x.name,
      theme: x.theme,
      exit_date: x.exit_date || x.day,
      exit: x.exit,
      net_pct: round(Number(x.net ?? x.float_ret ?? 0) * 100, 2),
      reason: x.exit_reason || "",
      held: x.held,
    })),
  };
}

function round(v, digits) {
  if (!Number.isFinite(Number(v))) return null;
  const p = Math.pow(10, digits);
  return Math.round(Number(v) * p) / p;
}

/** 从 quant_system.jsonl 读最近 N 条运行记录。 */
function recentRuns(root, limit) {
  const text = readText(join(root, "logs", "quant_system.jsonl"));
  if (!text) return [];
  const out = [];
  for (const line of text.split(/\r?\n/)) {
    const s = line.trim();
    if (!s) continue;
    try {
      out.push(JSON.parse(s));
    } catch {
      // 单行坏了不能挡住整块面板：跳过即可（run log 不是事实源）。
    }
  }
  return out.slice(-(limit || MAX_RUNS)).reverse();
}

/** 组装面板数据。纯函数（root + options 决定输出），便于单测与复用。 */
/** 读策略快照并做「过期检测」：逐个源文件重算 sha1，与快照记录比对。 */
function loadStrategy(root) {
  const snap = readJson(join(root, STRATEGY_REL), null);
  if (!snap || snap.schema !== 1 || !Array.isArray(snap.layers)) {
    return {
      ok: false,
      path: STRATEGY_REL,
      hint: "未生成策略快照：运行 python scripts/export_strategy.py",
    };
  }
  const base = resolve(root);
  const stale = [];
  for (const src of snap.sources || []) {
    const rel = String(src.path || "");
    const full = resolve(base, rel);
    if (!full.startsWith(base + sep)) {
      stale.push(rel);
      continue;
    }
    try {
      const sha1 = createHash("sha1").update(readFileSync(full)).digest("hex");
      if (sha1 !== String(src.sha1 || "")) stale.push(rel);
    } catch {
      stale.push(rel);
    }
  }
  return Object.assign({}, snap, {
    ok: true,
    path: STRATEGY_REL,
    stale: stale.length > 0,
    stale_files: stale,
  });
}

/** 给模型看的精简策略视图（层名/状态/摘要 + 模型 + 未启用方向）。 */
function compactStrategy(strategy) {
  if (!strategy || strategy.ok !== true) {
    return { ok: false, hint: (strategy && strategy.hint) || "未生成策略快照" };
  }
  const model = strategy.model || {};
  return {
    ok: true,
    generated_at: strategy.generated_at,
    stale: strategy.stale === true,
    stale_files: strategy.stale_files || [],
    headline: strategy.headline || "",
    model: {
      name: model.name || "",
      feature_set: model.feature_set || "",
      n_features: model.n_features || 0,
      trained_through: (model.meta || {}).trained_through || "",
    },
    layers: (strategy.layers || []).map((l) => ({
      id: l.id,
      name: l.name,
      status: l.status,
      summary: l.summary,
    })),
    not_live: (strategy.not_live || []).map((x) => ({
      name: x.name,
      status: x.status,
      reason: x.reason,
    })),
  };
}

function buildSummary(root, options) {
  const opts = options || {};
  const date = isDate(String(opts.date || "")) ? String(opts.date) : "";
  const warnings = [];
  const pickFile = latestPick(root, date);
  let pick = null;

  if (!pickFile) {
    warnings.push(date ? "未找到 " + date + " 的 pick 产物" : "未找到 data/live/pick_*.json —— 先跑 scripts/quant_system.py run");
  } else {
    const d = readJson(pickFile.path, null) || {};
    const action = d.action || {};
    const orders = action.orders || {};
    const budget = action.budget || {};
    const result = d.result || {};
    const rows = Array.isArray(orders.rows) ? orders.rows : [];
    const freshness = d.data_freshness || {};
    pick = {
      file: pickFile.name,
      date: pickFile.date,
      hhmm: pickFile.hhmm,
      as_of: d.as_of || "",
      as_of_source: d.as_of_source || "",
      generated_at: d.generated_at || "",
      moment: d.moment || (d.regime || {}).moment || "",
      moment_cn: (d.regime || {}).moment_cn || "",
      data_mode: (d.regime || {}).data_mode || "",
      data_freshness: freshness,
      data_pending_date: d.data_pending_date || "",
      news_dates_used: d.news_dates_used || [],
      news_fetch: d.news_fetch || null,
      regime: d.regime || {},
      n_orders: rows.length,
      orders: rows.map(slimOrder),
      skip_reason: orders.skip_reason || "",
      ranking: orders.ranking || "",
      ranking_actual: orders.ranking_actual || "",
      daily_top_n: orders.daily_top_n || 0,
      sampling: orders.sampling || null,
      gate: action.gate || null,
      budget: budget,
      funnel: result.funnel || null,
      theme_count: result.themes ? Object.keys(result.themes).length : 0,
      buy_recommendations: Array.isArray(result.buy_recommendations) ? result.buy_recommendations.length : 0,
      watch_only: Array.isArray(result.watch_only) ? result.watch_only.length : 0,
      unresolved_themes: result.unresolved_themes || [],
    };
    if (freshness.ok === false) {
      warnings.push("数据未就绪（data_freshness.ok=false）：" + String(freshness.note || "0 推荐可能是数据没到"));
    }
    if (pick.data_pending_date) {
      warnings.push("今日（" + pick.data_pending_date + "）日线尚未发布：本次口径为 T-1");
    }
    if (rows.length === 0) {
      warnings.push(pick.skip_reason || "今日 0 只推荐 —— 先看题材漏斗与环境档位，这不一定是策略结论");
    }
  }

  const day = date || (pick ? pick.date : "");
  const playbookRaw = day ? readJson(join(root, "reports", "playbook_" + day + ".json"), null) : null;
  let playbook = null;
  if (playbookRaw) {
    const orders = playbookRaw.orders || {};
    playbook = {
      date: playbookRaw.date || day,
      capital: playbookRaw.capital || 0,
      gate: playbookRaw.gate || null,
      budget: playbookRaw.budget || null,
      data_pending_date: playbookRaw.data_pending_date || "",
      n_orders: Array.isArray(orders.rows) ? orders.rows.length : 0,
      orders: (Array.isArray(orders.rows) ? orders.rows : []).map(slimOrder),
      generated_at: playbookRaw.generated_at || "",
    };
  } else if (day) {
    warnings.push("未找到同日计划书 reports/playbook_" + day + ".json（不影响选股面板）");
  }

  const track = trackStats(readJson(join(root, "data", "live", "track_state.json"), {}) || {});
  const health = readJson(join(root, "artifacts", "current_strategy_health.json"), null);
  const ladderRaw = readJson(join(root, "artifacts", "concept_ladder.json"), null);
  const ladder = ladderRaw && Array.isArray(ladderRaw.top)
    ? {
        date: ladderRaw.date || "",
        requested_date: ladderRaw.requested_date || "",
        date_source: ladderRaw.date_source || "",
        fell_back: Boolean(ladderRaw.fell_back),
        n_themes: ladderRaw.n_themes || 0,
        top: ladderRaw.top.slice(0, 12),
      }
    : null;

  return {
    ok: true,
    root,
    generated_at: new Date().toISOString(),
    date: day,
    pick,
    playbook,
    track,
    health,
    ladder,
    strategy: loadStrategy(root),
    runs: recentRuns(root, MAX_RUNS),
    warnings,
  };
}


// ---------------------------------------------------------------- agent tool

/** 工具返回：只带模型需要的字段，避免把整份 summary（含 runs/ladder/playbook）塞进上下文。 */
function toolData(root, date) {
  const s = buildSummary(root, { date: date || "" });
  const p = s.pick;
  return {
    ok: true,
    date: s.date,
    as_of: p ? p.as_of : "",
    pick_file: p ? p.file : null,
    n_orders: p ? p.n_orders : 0,
    skip_reason: p ? p.skip_reason : "",
    data_freshness: p ? p.data_freshness : null,
    data_pending_date: p ? p.data_pending_date : "",
    gate: p ? p.gate : null,
    funnel: p ? p.funnel : null,
    orders: p ? p.orders : [],
    warnings: s.warnings,
    track: {
      n_positions: s.track.n_positions,
      n_closed: s.track.n_closed,
      win_rate_pct: s.track.win_rate_pct,
      mean_net_pct: s.track.mean_net_pct,
      cum_net_pct: s.track.cum_net_pct,
      mdd_pct: s.track.mdd_pct,
    },
    health: s.health
      ? {
          roll12: s.health.roll12,
          total: s.health.total,
          cagr: s.health.cagr,
          mdd: s.health.mdd,
          ytd_2026: s.health.ytd_2026,
          last6m: s.health.last6m,
        }
      : null,
    strategy: compactStrategy(s.strategy),
  };
}

/** Agent 工具规格（chat 里问「今天推荐什么 / 为什么 0 推荐 / 系统健康吗」时由模型调用）。 */
function makeToolSpec(root) {
  return {
    name: "quant_dragon_daily",
    description:
      "读取 quant-dragon 本地选股产物：今日推荐（T+1 开盘买入、持有 3 个交易日、不设保护止损、第 3 日开盘卖）、" +
      "题材漏斗、数据新鲜度、持仓台账、策略健康，以及当前策略清单（用了哪些闸门/排序/仓位）。" +
      "用户问「今天推荐什么」「为什么 0 推荐」「系统最近怎么样」「用了哪些策略」时使用。" +
      "只读本机仓库，不联网、不下单。",
    parameters: {
      type: "object",
      properties: {
        date: { type: "string", description: "基准日 YYYYMMDD；不传取最新一份产物" },
      },
      required: [],
      additionalProperties: true,
    },
    output: {
      schema: { type: "string" },
      render: function (_args, value) {
        return [{ type: "text", text: String(value) }];
      },
    },
    timeoutMs: 15000,
    async execute(args) {
      const a = args || {};
      const date = String(a.date || "");
      if (date && !isDate(date)) {
        return JSON.stringify({ ok: false, error: "date 必须是 YYYYMMDD" });
      }
      return JSON.stringify(toolData(root, date));
    },
  };
}

/** 注册工具：动态插件走 harness 门面，静态 bundle 层走 tools 服务（与 dsh-xueqiu 同构）。 */
function registerTool(ctx, root) {
  const spec = makeToolSpec(root);
  if (typeof harness !== "undefined") {
    ctx.effect(() => harness.registerTool(ctx, harness.defineTool(spec)), "quant-dragon: tool");
    return;
  }
  ctx.inject(["tools"], (toolsCtx) => {
    toolsCtx.effect(() => toolsCtx.tools.register(spec), "quant-dragon: tool");
  });
}

// ---------------------------------------------------------------- backtest jobs

/** Python 解释器；可用 QUANT_DRAGON_PYTHON 覆盖。 */
const PYTHON = process.env.QUANT_DRAGON_PYTHON || "E:/anaconda3/python.exe";
const BT_TIMEOUT_MS = 180000;
const BT_MAX_BODY = 32768;
const BT_KEEP_MS = 10 * 60 * 1000;
const BT_RANKS = ["c_all3", "ma20_dist", "mom20", "amount", "vol_ratio", "turnover"];
const BT_BOUNDS = {
  top_n: [1, 10],
  hold_days: [1, 20],
  stop_pct: [0, 30],
  take_profit_pct: [0, 100],
  initial_capital: [100000, 100000000],
  min_price: [0, 10000],
  max_price: [0, 10000],
  min_pct: [-30, 30],
  max_pct: [-30, 30],
  min_amount_yi: [0, 10000],
  max_amount_yi: [0, 10000],
  min_turnover: [0, 100],
  max_turnover: [0, 100],
  min_circ_mv_yi: [0, 100000],
  max_circ_mv_yi: [0, 100000],
  min_mom20: [-100, 500],
  max_mom20: [-100, 500],
  min_dist_ma20: [-100, 100],
  max_dist_ma20: [-100, 100],
  min_vol_ratio: [0, 20],
  max_vol_ratio: [0, 20],
};
const BT_JOBS = new Map();
const BT_DIR = join(tmpdir(), "dsh-quant-dragon-backtest");

function validateBacktestParams(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new Error("参数必须是 JSON 对象");
  }
  const out = {};
  for (const k of ["start", "end"]) {
    const v = raw[k];
    if (v === undefined || v === null || v === "") continue;
    const s = String(v);
    if (!/^\d{8}$/.test(s)) throw new Error(k + " 必须是 YYYYMMDD");
    out[k] = s;
  }
  for (const [k, [lo, hi]] of Object.entries(BT_BOUNDS)) {
    const v = raw[k];
    if (v === undefined || v === null || v === "") continue;
    const n = Number(v);
    if (!Number.isFinite(n) || n < lo || n > hi) {
      throw new Error(k + " 超出范围 [" + lo + ", " + hi + "]");
    }
    if ((k === "top_n" || k === "hold_days") && !Number.isInteger(n)) {
      throw new Error(k + " 必须是整数");
    }
    out[k] = n;
  }
  if (raw.universe !== undefined && !["main", "all"].includes(String(raw.universe))) {
    throw new Error("universe 只能是 main 或 all");
  }
  if (raw.rank_by !== undefined && !BT_RANKS.includes(String(raw.rank_by))) {
    throw new Error("rank_by 不在允许列表");
  }
  for (const k of ["universe", "rank_by"]) {
    if (raw[k] !== undefined) out[k] = String(raw[k]);
  }
  for (const k of ["exclude_st", "exclude_limit_up"]) {
    if (raw[k] !== undefined) out[k] = Boolean(raw[k]);
  }
  if (out.start && out.end && out.start > out.end) throw new Error("start 不能晚于 end");
  return out;
}

const SIGNAL_BOUNDS = {
  cross_window: [0, 5],
  min_history_days: [20, 250],
};

function validateSignalParams(raw) {
  const base = validateBacktestParams(raw);
  const out = Object.assign({}, base);
  for (const k of ["volume_pattern", "kdj_macd"]) {
    if (raw[k] !== undefined) out[k] = Boolean(raw[k]);
  }
  for (const [k, [lo, hi]] of Object.entries(SIGNAL_BOUNDS)) {
    if (raw[k] === undefined || raw[k] === null || raw[k] === "") continue;
    const n = Number(raw[k]);
    if (!Number.isFinite(n) || n < lo || n > hi || !Number.isInteger(n)) {
      throw new Error(k + " 超出范围或不是整数");
    }
    out[k] = n;
  }
  if (raw.resonance !== undefined) {
    const r = String(raw.resonance);
    if (!["none", "ma", "vol", "any", "both"].includes(r)) {
      throw new Error("resonance 只能是 none/ma/vol/any/both");
    }
    out.resonance = r;
  }
  return out;
}

function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    let total = 0;
    const chunks = [];
    req.on("data", (chunk) => {
      total += chunk.length;
      if (total > limit) {
        reject(new Error("请求体过大"));
        try { req.destroy(); } catch { /* ignore */ }
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", reject);
  });
}

function pruneJobs() {
  const now = Date.now();
  for (const [id, job] of BT_JOBS) {
    if (job.status !== "running" && job.finished_ms && now - job.finished_ms > BT_KEEP_MS) {
      BT_JOBS.delete(id);
    }
  }
}

function jobView(job) {
  return {
    id: job.id,
    status: job.status,
    created_at: job.created_at,
    elapsed_sec: job.elapsed_sec,
    params: job.params,
    result: job.result,
    error: job.error,
  };
}

function createBacktestJob(root, params, scriptName) {
  pruneJobs();
  for (const job of BT_JOBS.values()) {
    if (job.status === "running") return { busy: true, job };
  }
  mkdirSync(BT_DIR, { recursive: true });
  const id = "bt_" + Date.now().toString(36) + "_" + randomUUID().slice(0, 6);
  const inFile = join(BT_DIR, id + ".in.json");
  const outFile = join(BT_DIR, id + ".out.json");
  writeFileSync(inFile, JSON.stringify(params), "utf8");
  const started = Date.now();
  const job = {
    id,
    status: "running",
    created_at: new Date().toISOString(),
    started_ms: started,
    finished_ms: 0,
    elapsed_sec: 0,
    params,
    result: null,
    error: "",
    child: null,
  };
  BT_JOBS.set(id, job);

  let stderr = "";
  let child;
  try {
    child = spawn(
      PYTHON,
      [join(root, "scripts", scriptName || "backtest_conditions.py"), "--input", inFile, "--output", outFile],
      {
        cwd: root,
        windowsHide: true,
        env: Object.assign({}, process.env, { PYTHONIOENCODING: "utf-8" }),
      },
    );
  } catch (error) {
    job.status = "error";
    job.error = "无法启动 Python：" + String((error && error.message) || error);
    job.finished_ms = Date.now();
    try { rmSync(inFile, { force: true }); } catch { /* ignore */ }
    return { job };
  }
  job.child = child;
  child.stderr.on("data", (d) => {
    stderr = (stderr + String(d)).slice(-4000);
  });
  const timer = setTimeout(() => {
    try { child.kill(); } catch { /* ignore */ }
    if (job.status === "running") {
      job.status = "error";
      job.error = "回测超时（" + Math.round(BT_TIMEOUT_MS / 1000) + " 秒），已终止";
      job.finished_ms = Date.now();
    }
  }, BT_TIMEOUT_MS);

  function cleanup() {
    try { rmSync(inFile, { force: true }); } catch { /* ignore */ }
    try { rmSync(outFile, { force: true }); } catch { /* ignore */ }
    job.child = null;
  }

  child.on("error", (error) => {
    clearTimeout(timer);
    job.status = "error";
    job.error = "无法启动 Python（" + PYTHON + "）：" + String((error && error.message) || error);
    job.elapsed_sec = round((Date.now() - started) / 1000, 1);
    job.finished_ms = Date.now();
    cleanup();
  });

  child.on("close", (code) => {
    clearTimeout(timer);
    if (job.status === "error") {
      cleanup();
      return;
    }
    job.elapsed_sec = round((Date.now() - started) / 1000, 1);
    job.finished_ms = Date.now();
    const out = readJson(outFile, null);
    if (code === 0 && out && out.ok) {
      job.status = "done";
      job.result = out;
      job.error = "";
    } else {
      job.status = "error";
      const tail = stderr.trim().split(/\r?\n/).filter(Boolean).slice(-3).join(" ");
      job.error = (out && out.error) || tail || ("Python 退出码 " + String(code));
    }
    cleanup();
  });

  return { job };
}

/** 一次性的 Python JSON 调用（LLM 解析 / 条件选股），不走 job 队列。 */
function runPythonJson(root, script, payload, timeoutMs) {
  return new Promise((resolve) => {
    mkdirSync(BT_DIR, { recursive: true });
    const id = "call_" + Date.now().toString(36) + "_" + randomUUID().slice(0, 6);
    const inFile = join(BT_DIR, id + ".in.json");
    const outFile = join(BT_DIR, id + ".out.json");
    writeFileSync(inFile, JSON.stringify(payload), "utf8");
    let child;
    try {
      child = spawn(PYTHON, [join(root, "scripts", script), "--input", inFile, "--output", outFile], {
        cwd: root,
        windowsHide: true,
        env: Object.assign({}, process.env, { PYTHONIOENCODING: "utf-8" }),
      });
    } catch (error) {
      resolve({ out: null, error: "无法启动 Python：" + String((error && error.message) || error) });
      return;
    }
    let stderr = "";
    let done = false;
    const timer = setTimeout(() => {
      try { child.kill(); } catch { /* ignore */ }
      finish(null, "Python 调用超时（" + Math.round(timeoutMs / 1000) + " 秒）");
    }, timeoutMs);
    function cleanup() {
      try { rmSync(inFile, { force: true }); } catch { /* ignore */ }
      try { rmSync(outFile, { force: true }); } catch { /* ignore */ }
    }
    function finish(out, error) {
      if (done) return;
      done = true;
      clearTimeout(timer);
      cleanup();
      resolve({ out: out, error: error || "" });
    }
    child.stderr.on("data", (d) => {
      stderr = (stderr + String(d)).slice(-4000);
    });
    child.on("error", (error) => {
      finish(null, "无法启动 Python（" + PYTHON + "）：" + String((error && error.message) || error));
    });
    child.on("close", (code) => {
      const out = readJson(outFile, null);
      if (out) {
        finish(out, "");
      } else {
        const tail = stderr.trim().split(/\r?\n/).filter(Boolean).slice(-3).join(" ");
        finish(null, tail || ("Python 退出码 " + String(code)));
      }
    });
  });
}

// ---------------------------------------------------------------- HTTP

function loopbackHostname(host) {
  const h = String(host || "").toLowerCase();
  return h === "127.0.0.1" || h === "localhost" || h === "[::1]" || h === "::1";
}

function isLoopback(req) {
  const host = String(req.headers.host || "");
  const hostname = host.replace(/^(.*[^:]):\d+$/, "$1");
  if (!loopbackHostname(hostname)) return false;
  const remote = String((req.socket && req.socket.remoteAddress) || "");
  if (!remote) return true;
  return remote === "::1" || remote === "127.0.0.1" || remote.startsWith("::ffff:127.");
}

function sendJson(res, body, status) {
  const text = JSON.stringify(body);
  res.writeHead(status || 200, {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
  });
  res.end(text);
}

function sendText(res, status, text, type) {
  res.writeHead(status, {
    "content-type": type || "text/plain; charset=utf-8",
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
  });
  res.end(text);
}

/** 路由表。只用 prefix 一条，内部按 pathname 分发（与 dsh-leekbox 同构）。 */
function makeRoutes(root, ctx) {
  return [
    {
      kind: "prefix",
      path: "/api/quantdragon",
      handler: async (req, res) => {
        if (!isLoopback(req)) {
          sendText(res, 403, "forbidden");
          return;
        }
        const url = new URL(req.url || "/", "http://127.0.0.1");
        const pathname = url.pathname;
        if (req.method === "POST") {
          const ctype = String(req.headers["content-type"] || "").toLowerCase();
          if (!ctype.includes("application/json")) {
            sendJson(res, { ok: false, error: "content-type 必须是 application/json" }, 415);
            return;
          }
          let raw;
          try {
            raw = JSON.parse(await readBody(req, BT_MAX_BODY));
            if (!raw || typeof raw !== "object" || Array.isArray(raw)) raw = {};
          } catch (error) {
            sendJson(res, { ok: false, error: String((error && error.message) || error) }, 400);
            return;
          }
          if (pathname === P.backtest) {
            let params;
            try {
              params = validateBacktestParams(raw);
            } catch (error) {
              sendJson(res, { ok: false, error: String((error && error.message) || error) }, 400);
              return;
            }
            let created;
            try {
              created = createBacktestJob(root, params);
            } catch (error) {
              sendJson(res, { ok: false, error: String((error && error.message) || error) }, 500);
              return;
            }
            if (created.busy) {
              sendJson(res, { ok: false, error: "已有回测在运行，请等它结束", job_id: created.job.id }, 429);
              return;
            }
            sendJson(res, { ok: true, job_id: created.job.id }, 202);
            return;
          }
          if (pathname === P.signalBacktest) {
            let params;
            try {
              params = validateSignalParams(raw);
            } catch (error) {
              sendJson(res, { ok: false, error: String((error && error.message) || error) }, 400);
              return;
            }
            let created;
            try {
              created = createBacktestJob(root, params, "backtest_signal_strategy.py");
            } catch (error) {
              sendJson(res, { ok: false, error: String((error && error.message) || error) }, 500);
              return;
            }
            if (created.busy) {
              sendJson(res, { ok: false, error: "已有回测在运行，请等它结束", job_id: created.job.id }, 429);
              return;
            }
            sendJson(res, { ok: true, job_id: created.job.id }, 202);
            return;
          }
          if (pathname === P.strategyParse) {
            const text = String(raw.text || "").trim();
            const mode = String(raw.mode || "backtest");
            if (!text || text.length > 2000) {
              sendJson(res, { ok: false, error: "策略文本长度需在 1-2000 字" }, 400);
              return;
            }
            if (mode !== "backtest" && mode !== "screen") {
              sendJson(res, { ok: false, error: "mode 只能是 backtest 或 screen" }, 400);
              return;
            }
            const r = await runPythonJson(root, "parse_strategy_nl.py", { text, mode }, 60000);
            if (!r.out) {
              sendJson(res, { ok: false, error: r.error || "策略解析失败" }, 500);
              return;
            }
            sendJson(res, r.out);
            return;
          }
          if (pathname === P.labScreen || pathname === P.labBacktest) {
            // ★ 请求体在上面 POST 分支已经读成 raw 了；这里再 readBody 会永久挂起：
            //   流已消费完，'end' 不会再触发，策略页点「选股」就卡死（2026-12-02 修）。
            const body = raw;
            const isBT = pathname === P.labBacktest;
            // ★ 实验副本（插件内，2026-12-02）：不改本地选股/回测引擎，实验参数只在副本里生效。
            const script = isBT ? "dsh-plugin-v2/lib/lab/backtest_lab.py" : "dsh-plugin-v2/lib/lab/pick_lab.py";
            const funnelPath = isBT ? null : join(tmpdir(), "quantbox-funnel-" + Date.now() + "-" + Math.random().toString(36).slice(2, 8) + ".json");
            const args = (isBT ? labBacktestArgs(body) : labScreenArgs(body, funnelPath)).concat(extraLabArgs(body, isBT));
            try {
              const out = await runLabPy(root, script, args, isBT ? 900000 : 300000);
              const i = out.indexOf("{");
              const j = JSON.parse(out.slice(i));
              // sendJson 的签名是 (res, body, status)：老代码把 status 写在第二位，
              // 结果 body 变成 "200"/"500"、状态码变成对象，前端只能读到乱码。
              if (isBT) {
                sendJson(res, { ok: true, n: j.n, cum: j.cum, mdd: j.mdd, win: j.win, by_year: j.by_year, last_date: j.last_date }, 200);
              } else {
                sendJson(res, { ok: true, date: j.date, market: j.market, n: j.n_candidates,
                  // 大盘量能闸门（可能为空对象/缺省）+ 逐层漏斗（大盘闸门拦下时为 null，前端用 market_gate 画一层）
                  market_gate: j.market_gate || null,
                  market_gates: Array.isArray(j.market_gates) ? j.market_gates : (j.market_gate ? [j.market_gate] : []),
                  market_pass: j.market_pass === undefined ? null : !!j.market_pass,
                  tech: Array.isArray(j.tech) ? j.tech : [],
                  funnel: funnelPath === null ? null : compactFunnel(funnelPath),
                  picks: (j.candidates || []).map(function (c) { return { code: c.code, name: c.name, pct: c.pct, sector: c.sector, sector5d: c.sector_5d, etf: c.sector_etf, abort: c.abort_open_above, turnover: c.turnover, rr: c.rr }; }) }, 200);
              }
            } catch (e) { sendJson(res, { ok: false, error: String((e && e.message) || e) }, 500); }
            finally { if (funnelPath !== null) { try { rmSync(funnelPath, { force: true }); } catch { /* ignore */ } } }
            return;
          }
          if (pathname === P.screen) {
            let params;
            try {
              params = validateBacktestParams(raw);
            } catch (error) {
              sendJson(res, { ok: false, error: String((error && error.message) || error) }, 400);
              return;
            }
            const r = await runPythonJson(root, "screen_conditions.py", params, 180000);
            if (!r.out) {
              sendJson(res, { ok: false, error: r.error || "条件选股失败" }, 500);
              return;
            }
            sendJson(res, r.out);
            return;
          }
          sendJson(res, { ok: false, error: "not found" }, 404);
          return;
        }
        if (req.method !== "GET" && req.method !== "HEAD") {
          sendText(res, 405, "method not allowed");
          return;
        }
        if (pathname.startsWith(P.backtest + "/")) {
          const id = pathname.slice((P.backtest + "/").length);
          if (!/^bt_[a-z0-9_]+$/.test(id)) {
            sendJson(res, { ok: false, error: "job id 不合法" }, 400);
            return;
          }
          const job = BT_JOBS.get(id);
          if (!job) {
            sendJson(res, { ok: false, error: "job not found" }, 404);
            return;
          }
          sendJson(res, { ok: true, job: jobView(job) });
          return;
        }
        if (pathname === P.backtest) {
          sendText(res, 405, "POST only");
          return;
        }
        if (pathname === P.health) {
          sendJson(res, { ok: true, root, version: version(), now: new Date().toISOString() });
          return;
        }
        if (pathname === P.summary) {
          const date = url.searchParams.get("date") || "";
          if (date && !isDate(date)) {
            sendJson(res, { ok: false, error: "date 必须是 YYYYMMDD" }, 400);
            return;
          }
          try {
            sendJson(res, buildSummary(root, { date }));
          } catch (error) {
            sendJson(res, { ok: false, error: String((error && error.message) || error) }, 500);
          }
          return;
        }
        if (pathname === P.clientGraph) {
          const cm = ctx && typeof ctx.get === "function" ? ctx.get("clientModules") : undefined;
          if (!cm) {
            sendJson(res, { ok: false, error: "clientModules service unavailable" }, 503);
            return;
          }
          let clientPath = null;
          try {
            clientPath = typeof cm.clientPath === "function" ? cm.clientPath("dsh-quant-dragon") : null;
          } catch (error) {
            clientPath = null;
          }
          sendJson(res, {
            ok: true,
            clientPath,
            graph: typeof cm.graph === "function" ? cm.graph() : null,
          });
          return;
        }
        if (pathname === P.playbook) {
          const date = url.searchParams.get("date") || "";
          if (!isDate(date)) {
            sendJson(res, { ok: false, error: "date 必须是 YYYYMMDD" }, 400);
            return;
          }
          const file = join(root, "reports", "playbook-" + date + ".html");
          if (!existsSync(file)) {
            sendText(res, 404, "not found");
            return;
          }
          sendText(res, 200, readFileSync(file), "text/html; charset=utf-8");
          return;
        }
        sendJson(res, { ok: false, error: "not found" }, 404);
      },
    },
  ];
}

/** Mount the routes; unregister on fiber disposal. */
function apply(ctx, config) {
  const root = resolve(String((config && config.root) || process.env.QUANT_DRAGON_ROOT || DEFAULT_ROOT));
  if (config && config.enabled === false) return;
  try {
    registerTool(ctx, root);
  } catch (error) {
    // 工具注册失败不能连累面板路由（host 只读面板才是主功能）。
    try {
      ctx.logger.warn("[quant-dragon] tool registration failed: " + String((error && error.message) || error));
    } catch {
      // ignore
    }
  }
  ctx.effect(
    () => {
      const disposers = makeRoutes(root, ctx).map((route) => ctx.webServer.register(route));
      return () => {
        for (const dispose of disposers) {
          try {
            dispose();
          } catch {
            // 卸载期失败不影响其它插件。
          }
        }
      };
    },
    "quant-dragon: routes",
  );
}

export { P as routes, DEFAULT_ROOT, apply, buildSummary, compactStrategy, inject, loadStrategy, makeRoutes, makeToolSpec, name, toolData, trackStats, validateBacktestParams, version };
export default { name, inject, apply };
