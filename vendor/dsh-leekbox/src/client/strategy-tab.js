// 量化看盘 QuantBox — 客户端 bundle 源码：策略页（大盘 → 板块 → 个股 三层约束 → 本地选股 / 回测）
// 由 build.mjs 打包进 lib/client.js（npm run build）；不要手改产物。
//
// 布局对齐「选股」页：所有约束装进同一张 lkb-scCard，三层各占一栏/一行，
// 枚举约束用 seg / 开关，数值约束用 rangeGroup，顶部一行预设一键切换。
// 历史版本是整页 iframe 表单：一个约束一行 input，改一个参数要先滚到那一行、
// 点一下、再滚回底部按钮 —— 这次改造就是为了消掉这段来回滚动。
import { h, useEffect, useState } from "./react.js";
import { API, api, describeError, fmt, fmtPct, openOnRow, trend } from "./core.js";

/**
 * 三层约束的默认值（与 config/v7.py 的口径一致：涨幅 6~99%、量比 1.2、
 * 市值 ≤800 亿、成交额 ≥5000 万、板块 5 日 ≥1%、只做最强 1 仓）。
 * 数值字段在 UI 里按字符串保存，提交时才转 Number —— 允许清空重填，
 * 不会因为中间态是 "" 就把 0 当成有效约束。
 */
const DEFAULT_FORM = {
	// ① 大盘 · 市场
	market_ma: "7", // 大盘闸门：上证收盘 ≥ MA_N 才开仓/出信号；0=不看大盘
	// 市场范围：勾选 = 排除。默认三块全排 + 排 ST，与 config/v7.py 的 EXCLUDE_PREFIX 一致。
	exclude_st: true,
	exclude_cyb: true,
	exclude_kcb: true,
	exclude_bj: true,
	min_list_days: "0", // 上市不足 N 个交易日的次新股不做；0=不限
	// 个股层：换手率区间 / 最小赔率（空 = 不限）
	turn_min: "",
	turn_max: "",
	min_rr: "",
	market_amt_min_yi: "0", // 上证成交额下限（亿元）；0=不限（大盘量能约束）
	// ② 板块
	sector_gate_pct: "3", // 行业近 5 日涨幅下限 %（实验表单预设，P01 关闭此项）
	align: true, // 牛市要求行业 ETF 多头排列
	concept: true, // 个股须属于至少一个概念多头
	rank: "insec", // 排序键：板块强度第一键 + 板块内当日涨幅最低优先（insec）
	sector_rank: "ret5", // 板块强度口径：近 5 日涨幅
	// ③ 个股
	ma: 7, // 突破用的短均线周期
	pct_min: "6",
	pct_max: "99",
	vol_min: "1.2",
	mkt_max: "800",
	amt_min: "5000",
	max_pick: 1,
	tail30_max: "0.5", // 信号日尾盘 30 分钟涨幅上限 %（-1=关闭，0.5 是实验预设）
	second_entry_days: "0", // 二次上车窗口（0=关闭，主系统已回退关闭）
	entry_ma28: true, // 突破日必须收在 MA28 上方（主系统硬性前提）
	as_of: "",
};

/**
 * 预设：点一下就把整组约束切过去，省掉「逐项选择」。
 * patch 只写与默认值不同的键，其余继承 DEFAULT_FORM。
 */
const PRESETS = [
	{ key: "default", label: "默认", desc: "v7 收盘信号原口径：只做最强、1 仓", patch: {} },
	{
		key: "loose",
		label: "宽松",
		desc: "放宽涨幅/量比/市值与板块门槛，多出票",
		patch: { pct_min: "3", vol_min: "1.0", mkt_max: "1500", amt_min: "3000", sector_gate_pct: "0", max_pick: 3 },
	},
	{
		key: "strict",
		label: "严格",
		desc: "只留最强板块里的强票，单票单仓",
		patch: { pct_min: "7", vol_min: "1.5", mkt_max: "500", amt_min: "8000", sector_gate_pct: "2", max_pick: 1 },
	},
];

const MA_OPTS = [5, 7, 10, 20];
/** 实验技术信号（与 lib/lab/tech.py 同名）；勾选 = AND 过滤，选股与回测同时生效。 */
const TECH_OPTIONS = [
	["macdGold", "MACD金叉"],
	["kdjGold", "KDJ金叉"],
	["rsiOversold", "RSI超卖<30"],
	["aboveMa60", "站上MA60"],
	["volumeSurge", "放量>2×"],
	["newHigh60", "创60日新高"],
	["upStreak", "连涨≥3"],
	["bollBreak", "破布林上轨"],
];

/** 进阶参数（仅回测）：枚举型。空值 = 跟随基线，不下发。 */
const LAB_SELECTS = [
	{ k: "entry_mode", label: "买入形态", opts: [["", "默认：放量突破"], ["breakout", "放量突破"], ["support", "回踩支撑"], ["pullback", "回调确认"]] },
	{ k: "breakout_mode", label: "突破定义", opts: [["", "默认：上穿MA7"], ["ma7", "上穿MA7"], ["high20", "破20日高"], ["high60", "破60日高"]] },

	{ k: "exit_mode", label: "卖出模式", opts: [["", "默认：全部"], ["all", "全部信号"], ["loose", "宽松"]] },
	{ k: "concept_pool", label: "概念池", opts: [["", "默认：成员≥50"], ["ge50", "成员≥50"], ["all", "全部"], ["turn50", "换手前50"], ["bull30", "多头30"], ["top60", "前60"]] },
	{ k: "bear_mode", label: "熊市模式", opts: [["", "默认：红利"], ["div", "只做红利"], ["bull", "只做多头"], ["both", "两者都做"]] },
	{ k: "rr_veto", label: "赔率否决位置", opts: [["", "默认：换下一只"], ["candidate", "换下一只"], ["order", "当日空仓"]] },
];

/** 进阶参数（仅回测）：数值型。留空 = 跟随基线。 */
const LAB_NUMS = [
	{ k: "exit_ma56", label: "破MA56卖出(0/1)", ph: "0" },
	{ k: "exit_false_break", label: "假突破止损(日)", ph: "0" },
	{ k: "exit_resistance", label: "触压卖出(日)", ph: "0" },
	{ k: "min_resonance", label: "概念共振 ≥N", ph: "0" },
	{ k: "min_share_chg", label: "ETF份额5日变化 %", ph: "" },
	{ k: "max_per_sec", label: "单板块最多 N 只", ph: "" },
	{ k: "market_buf", label: "大盘缓冲 %", ph: "0" },
	{ k: "etf_score", label: "ETF评分(0/1)", ph: "0" },
	{ k: "market_ma28", label: "加MA28闸门(0/1)", ph: "0" },
];

/** 漏斗里哪些层是面板可调的（其余是策略内置条件，行尾标「固定」）。 */
const PANEL_STAGES = new Set(["S6", "S7", "S10", "S11", "S12", "S13", "S14", "S15", "S16", "S17", "S18", "S19", "S20", "S21", "S23", "LAB_TECH", "LAB_TURN", "LAB_RR"]);

/** 数值类字段的统一栅格：同一层里的输入框等宽、成行对齐。 */
const NUM_ROW = { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(150px,1fr))", gap: "10px 12px" };
const PICK_OPTS = [1, 2, 3];

/** 市场范围开关（勾选 = 排除）。键名与后端 / lab*Args 的字段一一对应。 */
const UNIVERSE_CHIPS = [
	{ k: "exclude_st", label: "排除 ST/退" },
	{ k: "exclude_cyb", label: "排除创业板" },
	{ k: "exclude_kcb", label: "排除科创板" },
	{ k: "exclude_bj", label: "排除北交所" },
];

/** 数值字段：空串/非法值回退到 fallback，避免把 NaN 发给服务端。 */
function numOf(v, fallback) {
	const s = String(v ?? "").trim();
	if (s === "") return fallback;
	const n = Number(s);
	return Number.isFinite(n) ? n : fallback;
}

/** 面板 → 服务端参数（字段名与服务端 labScreenArgs / labBacktestArgs 对齐）。 */
function buildParams(form, tech, lab) {
	const params = {
		// 大盘闸门：均线周期可填，0 表示关闭（后端据此把回测切到 all-off）
		market_ma: numOf(form.market_ma, 0),
		market_gate: numOf(form.market_ma, 0) > 0 ? "on" : "off",
		// 市场范围：板块/ST 开关 + 次新过滤
		exclude_st: form.exclude_st ? 1 : 0,
		exclude_cyb: form.exclude_cyb ? 1 : 0,
		exclude_kcb: form.exclude_kcb ? 1 : 0,
		exclude_bj: form.exclude_bj ? 1 : 0,
		min_list_days: numOf(form.min_list_days, 0),
		market_amt_min_yi: numOf(form.market_amt_min_yi, 0),
		// 实验：技术信号（AND）+ 进阶参数（仅回测生效）
		// 换手率区间 / 最小赔率：留空则不下发（跟随引擎默认 = 不限）
		turn_min: String(form.turn_min ?? "").trim() === "" ? undefined : numOf(form.turn_min, 0),
		turn_max: String(form.turn_max ?? "").trim() === "" ? undefined : numOf(form.turn_max, 100),
		min_rr: numOf(form.min_rr, 0),
		tech: TECH_OPTIONS.filter(([k]) => tech && tech[k]).map(([k]) => k),
		lab: Object.assign({}, lab || {}),
		sector_gate_pct: numOf(form.sector_gate_pct, 3),
		rank: form.rank || "insec",
		sector_rank: form.sector_rank || "ret5",
		tail30_max: numOf(form.tail30_max, 0.5),
		second_entry_days: numOf(form.second_entry_days, 0),
		entry_ma28: form.entry_ma28 ? 1 : 0,
		align: form.align ? 1 : 0,
		concept: form.concept ? 1 : 0,
		ma_period: form.ma,
		pct_min: numOf(form.pct_min, 6),
		pct_max: numOf(form.pct_max, 99),
		vol_ratio_min: numOf(form.vol_min, 1.2),
		mkt_max_yi: numOf(form.mkt_max, 800),
		amt_min_wan: numOf(form.amt_min, 5000),
		max_pick: form.max_pick,
	};
	const asOf = String(form.as_of ?? "").trim();
	if (asOf !== "") params.as_of = asOf;
	return params;
}

/** 基准日只接受 8 位数字；其它写法的报错在点击时立刻给出，不要等服务端。 */
function checkForm(form) {
	const asOf = String(form.as_of ?? "").trim();
	if (asOf !== "" && !/^\d{8}$/.test(asOf)) return "基准日要 8 位数字，例如 20261130；留空则取最新交易日";
	if (numOf(form.pct_min, null) === null || numOf(form.pct_max, null) === null) return "涨幅区间必须是数字";
	if (numOf(form.pct_min, 6) > numOf(form.pct_max, 99)) return "涨幅下限不能高于上限";
	const tmin = String(form.turn_min ?? "").trim();
	const tmax = String(form.turn_max ?? "").trim();
	if (tmin !== "" && tmax !== "" && Number(tmin) > Number(tmax)) return "换手率下限不能高于上限";
	if (numOf(form.min_rr, 0) < 0) return "最小赔率不能为负";
	return "";
}

/** 当前参数命中的预设；都不命中就是「自定义」。 */
function presetOf(form) {
	for (const p of PRESETS) {
		const base = { ...DEFAULT_FORM, ...p.patch };
		const same = Object.keys(DEFAULT_FORM).every((k) => String(form[k]) === String(base[k]));
		if (same) return p.key;
	}
	return "custom";
}

/** 相对默认口径改了几项（自定义时显示在头部）。 */
function changedCount(form) {
	return Object.keys(DEFAULT_FORM).filter((k) => String(form[k]) !== String(DEFAULT_FORM[k])).length;
}

/** 一屏看全的有效约束，省得用眼睛把每个输入框再扫一遍。 */
function summaryText(form, techCount) {
	const parts = [
		"涨幅 " + (form.pct_min || "—") + "–" + (form.pct_max || "—") + "%",
		"量比 ≥" + (form.vol_min || "—"),
		"市值 ≤" + (form.mkt_max || "—") + "亿",
		"成交额 ≥" + (form.amt_min || "—") + "万",
		"板块5日 ≥" + (form.sector_gate_pct || "—") + "%",
		"MA" + form.ma + " 突破",
		form.rank === "insec" ? "板块内最强" : "排序 " + (form.rank || "sector"),
		form.max_pick + " 只",
	];
	if (form.align) parts.push("ETF多头");
	if (form.concept) parts.push("概念多头");
	const maN = numOf(form.market_ma, 0);
	parts.push(maN > 0 ? "大盘≥MA" + maN : "不看大盘");
	// 市场范围：默认全排时压缩成一句，放开某块时单独点出来。
	const scope = [
		form.exclude_st && "除ST",
		form.exclude_cyb && "除创业",
		form.exclude_kcb && "除科创",
		form.exclude_bj && "除北交",
	].filter(Boolean);
	parts.push(scope.length === 4 ? "仅主板" : scope.length === 0 ? "全市场" : scope.join("/"));
	const listDays = numOf(form.min_list_days, 0);
	if (listDays > 0) parts.push("上市≥" + listDays + "日");
	const mktAmt = numOf(form.market_amt_min_yi, 0);
	if (mktAmt > 0) parts.push("大盘成交额≥" + mktAmt + "亿");
	if (String(form.turn_min).trim() !== "" || String(form.turn_max).trim() !== "") {
		parts.push("换手 " + (form.turn_min || "0") + "–" + (form.turn_max || "∞") + "%");
	}
	const t30 = numOf(form.tail30_max, 0.5);
	if (t30 >= 0) parts.push("尾盘≤" + t30 + "%");
	const secEntry = numOf(form.second_entry_days, 0);
	if (secEntry > 0) parts.push("二次上车 " + secEntry + "日");
	const rrMin = numOf(form.min_rr, 0);
	if (rrMin > 0) parts.push("赔率≥" + rrMin);
	if (techCount > 0) parts.push("技术信号 " + techCount + " 项");
	return parts.join(" · ");
}

function Switch({ on, onClick, children }) {
	return h(
		"label",
		{ className: "lkb-switch", "data-on": on ? "true" : "false", onClick, role: "switch", "aria-checked": on ? "true" : "false" },
		h("span", { className: "lkb-switchTrack" }),
		children
	);
}

function Seg({ value, options, onPick, labelOf }) {
	return h(
		"div",
		{ className: "lkb-seg" },
		options.map((v) =>
			h(
				"button",
				{ key: String(v), type: "button", className: "lkb-segBtn", "data-active": String(value) === String(v) ? "true" : "false", onClick: () => onPick(v) },
				labelOf ? labelOf(v) : String(v)
			)
		)
	);
}

/** 一层约束：标题 + 右上角作用提示，视觉上复用选股页的信号分组卡。 */
function Layer({ title, hint, children, style }) {
	return h("div", { className: "lkb-sigGroup", style: style || null }, [
		h("div", { key: "t", className: "lkb-sigGroupTitle" }, [h("span", { key: "l" }, title), hint ? h("span", { key: "h", className: "lkb-sigCount" }, hint) : null]),
		h("div", { key: "b", style: { display: "flex", flexDirection: "column", gap: 10 } }, children),
	]);
}

function Field({ label, title, children }) {
	return h("div", { className: "lkb-condBlock" }, [
		h("div", { key: "l", className: "lkb-scFieldLabel", title: title || "" }, label),
		children,
	]);
}

function Kpi({ label, value, tone }) {
	return h("div", { style: { flex: "1 1 120px", minWidth: 110, padding: "10px 12px", background: "var(--dsw-alias-bg-base,#fff)", border: "1px solid var(--dsw-alias-border-l1,#eef0f3)", borderRadius: 10 } }, [
		h("div", { key: "l", style: { fontSize: 11, color: "var(--dsw-alias-label-secondary,#7c8290)" } }, label),
		h("div", { key: "v", style: { fontSize: 20, fontWeight: 800, marginTop: 3, color: tone || "inherit", fontVariantNumeric: "tabular-nums" } }, value),
	]);
}

/**
 * 漏斗卡：按「**这一层通过多少只、进入下一层**」读，标签是正向条件。
 * - 条形长度 = remain / 全库（越往下越短，就是漏斗形状）；
 * - 只画剔除量 ≥ 全库 0.5% 的层，其余合并成一行，否则 25 层会把面板撑爆。
 */
function FunnelCard({ funnel, gates }) {
	const stages = funnel && Array.isArray(funnel.stages) ? funnel.stages : [];
	const universe = (funnel && funnel.universe) || 0;
	const minCut = universe > 0 ? Math.max(1, Math.round(universe * 0.005)) : 1;
	// 大层必显示；**最后三层无条件显示** —— 收尾那几层剔除量都很小，
	// 但往往正是把候选清零的地方（今天就是最后 2 只死在「近20日量能」）。
	const tailStart = Math.max(0, stages.length - 3);
	const shown = (s, i) => s.cut >= minCut || i >= tailStart;
	const rows = stages.filter(shown);
	const small = stages.filter((s, i) => !shown(s, i));
	const smallCut = small.reduce((a, s) => a + s.cut, 0);
	const labelOf = (s) => String(s.label || s.stage || "");
	const num = (v) => (v === null || v === void 0 ? "—" : String(v));
	const barPct = (remain) => Math.max(2, Math.round((remain / Math.max(1, universe)) * 100)) + "%";
	const sharePct = (remain) => (universe > 0 ? ((remain / universe) * 100).toFixed(1) + "%" : "—");
	return h("div", { className: "lkb-scCard", style: { marginTop: 10, padding: "10px 14px", gap: 6 } }, [
		h("div", { key: "h", className: "lkb-resSummary", style: { padding: "0 0 2px" } }, [
			h(
				"span",
				{ key: "l" },
				universe > 0
					? "漏斗 · 入池 " + universe + " 只 → 逐层通过 → 最终 " + num(funnel.survivors) + " 只"
					: "为什么 0 只"
			),
			h("span", { key: "r", className: "lkb-status" }, funnel && funnel.date ? funnel.date + " · " + (funnel.market || "") : "大盘闸门"),
		]),
		(gates || []).map((g) =>
			h(
				"div",
				{ key: "gate-" + (g.key || g.label), style: { fontSize: 11.5, padding: "5px 9px", borderRadius: 8, background: g.pass ? "#ebfbee" : "#fff5f5", color: g.pass ? "#2b8a3e" : "#c92a2a" } },
				(g.pass ? "✓ " : "✗ ") + (g.label || "大盘闸门") + " · " + (g.detail || ("实际 " + num(g.value))) + (g.pass ? "（通过）" : "（未达标 → 当日空仓）")
			)
		),
		rows.length > 0
			? h("div", { key: "legend", style: { fontSize: 10.5, color: "var(--dsw-alias-label-tertiary,#a2a7b3)", paddingTop: 1 } },
					"标「固定」的是策略内置条件（行业趋势、MA28、板块低点等），面板不开放；其余层对应上面的三层约束。")
			: null,
		rows.map((s) =>
			h("div", { key: s.stage || labelOf(s), style: { display: "flex", alignItems: "center", gap: 8, fontSize: 11.5 } }, [
				h("span", { key: "l", style: { width: 196, flex: "none", color: "var(--dsw-alias-label-secondary,#5f6672)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }, title: labelOf(s) }, labelOf(s)),
				PANEL_STAGES.has(s.stage)
					? null
					: h("span", { key: "fx", title: "策略内置条件，面板不开放调节", style: { flex: "none", fontSize: 9.5, padding: "0 5px", borderRadius: 99, background: "var(--dsw-alias-bg-layer-1,#f1f3f5)", color: "var(--dsw-alias-label-tertiary,#a2a7b3)" } }, "固定"),
				h(
					"div",
					{ key: "b", style: { flex: 1, height: 6, borderRadius: 99, background: "var(--dsw-alias-bg-layer-1,#eef0f3)", overflow: "hidden" } },
					h("div", { style: { width: barPct(s.remain), height: "100%", background: "linear-gradient(90deg,#4c6ef5,#6741d9)" } })
				),
				h("span", { key: "c", style: { width: 84, textAlign: "right", fontWeight: 600, fontVariantNumeric: "tabular-nums" } }, num(s.remain) + " 只通过"),
				h("span", { key: "r", style: { width: 52, textAlign: "right", color: "var(--dsw-alias-label-tertiary,#868e96)", fontVariantNumeric: "tabular-nums" } }, sharePct(s.remain)),
			])
		),
		small.length > 0
			? h("div", { key: "rest", style: { fontSize: 11, color: "var(--dsw-alias-label-tertiary,#868e96)" } },
					"另有 " + small.length + " 个小层合计再剔除 " + smallCut + " 只（每层 < 0.5% 全库）")
			: null,

	]);
}

export function StrategyTab({ onOpen }) {
	const [form, setForm] = useState(DEFAULT_FORM);
	// job: { kind: "screen" | "bt", status: "running" | "done" | "error", startedAt, data?, error? }
	const [job, setJob] = useState(null);
	const [elapsed, setElapsed] = useState(0);
	// 实验能力：技术信号（AND）与进阶回测参数；默认全空 = 与基线逐位一致。
	const [tech, setTech] = useState({});
	const [lab, setLab] = useState({});

	// 运行中每秒刷一次秒表：python 一次性跑完才返回，没有服务端进度可轮询，
	// 至少让用户看到「还在动」。
	useEffect(() => {
		if (job === null || job.status !== "running") return undefined;
		const started = job.startedAt;
		const tick = () => setElapsed(Math.floor((Date.now() - started) / 1000));
		tick();
		const id = setInterval(tick, 1000);
		return () => clearInterval(id);
	}, [job]);

	const setField = (k, v) => setForm((prev) => ({ ...prev, [k]: v }));
	const applyPreset = (key) => {
		const preset = PRESETS.find((p) => p.key === key);
		setForm({ ...DEFAULT_FORM, ...(preset ? preset.patch : {}) });
	};
	const reset = () => {
		setForm(DEFAULT_FORM);
		setTech({});
		setLab({});
		setJob(null);
	};

	const running = job !== null && job.status === "running";
	const run = (kind) => {
		if (running) return;
		const bad = checkForm(form);
		if (bad !== "") {
			setJob({ kind, status: "error", error: bad });
			return;
		}
		const params = buildParams(form, tech, lab);
		const startedAt = Date.now();
		setElapsed(0);
		setJob({ kind, status: "running", startedAt });
		// 回测跑 2022 至今全量，服务端上限 15 分钟；选股首次要加载本地行情，上限 5 分钟。
		api(kind === "bt" ? API.labBacktest : API.labScreen, { method: "POST", body: params, timeoutMs: kind === "bt" ? 900000 : 300000 })
			.then((data) => setJob({ kind, status: "done", startedAt, data, at: Date.now() }))
			.catch((e) => setJob({ kind, status: "error", startedAt, error: describeError(e) }));
	};

	const techCount = TECH_OPTIONS.filter(([k]) => tech[k]).length;
	const active = presetOf(form);
	const changed = changedCount(form);
	const preset = PRESETS.find((p) => p.key === active);
	const jobError = job !== null && job.status === "error" ? job.error : "";
	const result = job !== null && job.status === "done" ? job.data : null;
	const picks = result && Array.isArray(result.picks) ? result.picks : [];
	// 大盘闸门可能有多条（成交额 / MA），新服务端回数组，旧服务端只有单个对象。
	const gates = result
		? Array.isArray(result.market_gates)
			? result.market_gates
			: result.market_gate
				? [result.market_gate]
				: []
		: [];
	const byYear = result && result.by_year && typeof result.by_year === "object" ? result.by_year : {};

	const rangeInput = (k, placeholder) =>
		h("input", { className: "lkb-input", value: form[k], inputMode: "decimal", placeholder, onChange: (e) => setField(k, e.target.value) });

	return h("div", { className: "lkb-sc" }, [
		// ---- 头部：标题 + 预设 ----
		h("div", { key: "head", className: "lkb-scHead" }, [
			h("div", { key: "t" }, [
				h("div", { key: "a", className: "lkb-scTitle" }, "🧭 策略实验室"),
				h("div", { key: "b", className: "lkb-scSub" }, "大盘 → 板块 → 个股 三层约束；插件内实验副本（lib/lab），不影响本地选股系统"),
			]),
			h("div", { key: "r", style: { display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" } }, [
				h("div", { key: "seg", className: "lkb-seg" }, PRESETS.map((p) => h("button", { key: p.key, type: "button", className: "lkb-segBtn", title: p.desc, "data-active": active === p.key ? "true" : "false", onClick: () => applyPreset(p.key) }, p.label))),
				h("span", { key: "n", className: "lkb-sigCount", "data-n": active === "custom" ? "true" : "false", title: "与默认口径不同的项数" }, active === "custom" ? "自定义 · 改 " + changed + " 项" : (preset ? preset.desc : "")),
			]),
		]),

		// ---- 约束卡：三层一屏装下 ----
		h("div", { key: "card", className: "lkb-scCard" }, [
			h("div", { key: "sum", className: "lkb-status", style: { padding: "0 2px", flexWrap: "wrap" } }, [
				h("span", { key: "l", style: { color: "var(--dsw-alias-label-secondary,#5f6672)", fontWeight: 600 } }, "当前约束"),
				h("span", { key: "v" }, summaryText(form, techCount)),
			]),

			h("div", { key: "l12", className: "lkb-scRow", style: { gap: 12, alignItems: "stretch" } }, [
				h(Layer, { key: "mkt", title: "① 大盘 · 市场", hint: "做不做 / 做哪类", style: { flex: "1.4 1 420px", minWidth: 0 } }, [
					// 开关类放一组
					h(
						Field,
						{ key: "scope", label: "市场范围（勾选 = 排除）", title: "取消勾选就把该板块放回股票池；默认与 config/v7.py 的 EXCLUDE_PREFIX 一致" },
						h(
							"div",
							{ className: "lkb-sigGroups", style: { gridTemplateColumns: "repeat(auto-fit,minmax(104px,1fr))", gap: 6 } },
							UNIVERSE_CHIPS.map((u) =>
								h(
									"button",
									{ key: u.k, type: "button", className: "lkb-chip2", "data-on": form[u.k] ? "true" : "false", "aria-pressed": form[u.k] ? "true" : "false", onClick: () => setField(u.k, !form[u.k]), style: { justifyContent: "center" } },
									h("span", { className: "lkb-chip2Dot" }),
									u.label
								)
							)
						)
					),
					h("div", { key: "div1", className: "lkb-scDivider" }),
					// 填写类放一组（同一行，等宽对齐）
					h("div", { key: "nums", style: NUM_ROW }, [
						h(
							Field,
							{ key: "gate", label: "大盘闸门（≥ MA N）", title: "上证收盘 ≥ 上证 MA_N 才开仓/出信号，跌破 MA_N 全部清仓；填 0 = 不看大盘。回测与选股都按这个周期判断。" },
							h(
								"div",
								{ className: "lkb-rangeGroup" },
								h("span", { className: "lkb-unit" }, "MA"),
								h("input", { className: "lkb-input", value: form.market_ma, inputMode: "numeric", placeholder: "7", onChange: (ev) => setField("market_ma", ev.target.value.replace(/\D/g, "").slice(0, 3)) }),
								h("span", { className: "lkb-unit" }, "日")
							)
						),
						h(
							Field,
							{ key: "list", label: "上市 ≥ N 个交易日", title: "次新股过滤：0=不限；按行情面板首个有效收盘估算上市日" },
							h(
								"div",
								{ className: "lkb-rangeGroup" },
								h("span", { className: "lkb-unit" }, "≥"),
								h("input", { className: "lkb-input", value: form.min_list_days, inputMode: "numeric", placeholder: "0", onChange: (ev) => setField("min_list_days", ev.target.value.replace(/\D/g, "").slice(0, 4)) }),
								h("span", { className: "lkb-unit" }, "交易日")
							)
						),
						h(
							Field,
							{ key: "mktamt", label: "上证成交额 ≥ N 亿", title: "大盘量能约束：信号日上证成交额低于该值就当日空仓（0=不限）。回测里只挡开仓，不影响卖出。" },
							h(
								"div",
								{ className: "lkb-rangeGroup" },
								h("span", { className: "lkb-unit" }, "≥"),
								h("input", { className: "lkb-input", value: form.market_amt_min_yi, inputMode: "numeric", placeholder: "0", onChange: (ev) => setField("market_amt_min_yi", ev.target.value.replace(/\D/g, "").slice(0, 6)) }),
								h("span", { className: "lkb-unit" }, "亿")
							)
						),
					]),
				]),
				h(Layer, { key: "sector", title: "② 板块", hint: "做哪个方向", style: { flex: "1 1 300px", minWidth: 0 } }, [
					h(Field, { key: "sec", label: "行业近5日门槛 %", title: "只在近 5 日上涨的行业里选股；0=不设门槛" }, h("div", { className: "lkb-rangeGroup" }, h("span", { className: "lkb-unit" }, "≥"), rangeInput("sector_gate_pct", "1"), h("span", { className: "lkb-unit" }, "%"))),
					h("div", { key: "div2", className: "lkb-scDivider" }),
					h("div", { key: "sw", style: { display: "grid", gridTemplateColumns: "repeat(2,minmax(0,1fr))", gap: "10px 12px" } }, [
						h(Field, { key: "al", label: "ETF 多头（牛市校验）", title: "只在牛市（MA7>MA28>MA56）校验行业 ETF 多头排列；熊市/震荡日不拦截" }, h(Switch, { on: form.align, onClick: () => setField("align", !form.align) }, form.align ? "要求排列" : "不要求")),
						h(Field, { key: "cc", label: "概念多头（牛市校验）", title: "只在牛市校验个股至少命中一个概念多头；熊市/震荡日不拦截" }, h(Switch, { on: form.concept, onClick: () => setField("concept", !form.concept) }, form.concept ? "要求命中" : "不要求")),
					]),
				]),
				]),

				h(Layer, { key: "stock", title: "③ 个股", hint: "买什么" }, [
					// 数值类同一行等宽
					h("div", { key: "nums", style: NUM_ROW }, [
						h(Field, { key: "pct", label: "信号日涨幅 %", title: "放量突破的当日涨幅区间" }, h("div", { className: "lkb-rangeGroup" }, rangeInput("pct_min", "最低"), h("span", { className: "lkb-rangeTilde" }, "—"), rangeInput("pct_max", "最高"))),
						h(Field, { key: "vol", label: "量比下限", title: "相对前 5 日均量的放量倍数" }, h("div", { className: "lkb-rangeGroup" }, h("span", { className: "lkb-unit" }, "≥"), rangeInput("vol_min", "1.2"))),
						h(
							Field,
							{ key: "turn", label: "换手率 %", title: "信号日换手率区间（同花顺/东财口径的 turnover_rate）；留空 = 不限" },
							h("div", { className: "lkb-rangeGroup" },
								h("input", { className: "lkb-input", value: form.turn_min, inputMode: "decimal", placeholder: "不限", onChange: (ev) => setField("turn_min", ev.target.value.replace(/[^\d.]/g, "")) }),
								h("span", { className: "lkb-rangeTilde" }, "—"),
								h("input", { className: "lkb-input", value: form.turn_max, inputMode: "decimal", placeholder: "不限", onChange: (ev) => setField("turn_max", ev.target.value.replace(/[^\d.]/g, "")) })
							)
						),
						h(Field, { key: "tail30", label: "尾盘30分 ≤ %", title: "实验室尾盘涨幅上限，设为 -1 关闭。生产 P01 单独取配置。" },
							h("input", { className: "lkb-input", value: form.tail30_max, inputMode: "decimal", placeholder: "0.5", onChange: (ev) => setField("tail30_max", ev.target.value) })),
						h(Field, { key: "second", label: "二次上车（日）", title: "突破后 N 日内回踩 MA7 不破且再放量（主系统已回退为 0=关闭）" },
							h("input", { className: "lkb-input", value: form.second_entry_days, inputMode: "numeric", placeholder: "0", onChange: (ev) => setField("second_entry_days", ev.target.value) })),
						h(Field, { key: "rr", label: "最小赔率（压力/支撑）", title: "赔率 = 上方空间 / 下方空间：压力取近20日最高（创新高用 1×ATR20 外推），支撑取 MA7/MA28/近20日最低中低于现价者；0/空 = 不限。口径与回测 --min-rr 一致" }, h("div", { className: "lkb-rangeGroup" }, h("span", { className: "lkb-unit" }, "≥"), h("input", { className: "lkb-input", value: form.min_rr, inputMode: "decimal", placeholder: "不限", onChange: (ev) => setField("min_rr", ev.target.value.replace(/[^\d.]/g, "")) }))),
						h(Field, { key: "mv", label: "市值上限 亿", title: "超过视为大盘股、弹性不足" }, h("div", { className: "lkb-rangeGroup" }, h("span", { className: "lkb-unit" }, "≤"), rangeInput("mkt_max", "800"), h("span", { className: "lkb-unit" }, "亿"))),
						h(Field, { key: "amt", label: "成交额下限 万", title: "流动性门槛，5000 万 = 0.5 亿" }, h("div", { className: "lkb-rangeGroup" }, h("span", { className: "lkb-unit" }, "≥"), rangeInput("amt_min", "5000"), h("span", { className: "lkb-unit" }, "万"))),
						h(Field, { key: "date", label: "基准日（可空）", title: "留空=最新交易日；格式 20261130" }, h("input", { className: "lkb-input", value: form.as_of, placeholder: "最新交易日", onChange: (e) => setField("as_of", e.target.value.replace(/\D/g, "").slice(0, 8)) })),
					]),
					h("div", { key: "div3", className: "lkb-scDivider" }),
					// 选择类同一行
					h("div", { key: "enums", style: { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(220px,1fr))", gap: "10px 12px" } }, [
						h(Field, { key: "rank", label: "实验排序键", title: "板块强度第一键 + 板块内当日涨幅最低优先（insec）；改动只影响选股/回测的排序" },
							h("select", { className: "lkb-input lkb-scSelect", value: form.rank, onChange: (ev) => setField("rank", ev.target.value) },
								[["insec", "板块内涨幅最低优先"], ["sector", "行业强度"], ["gain", "自板块低点涨幅"], ["conc", "概念数"]].map(([v, t]) => h("option", { key: v, value: v }, t)))),
						h(Field, { key: "srank", label: "板块强度口径", title: "第一排序键用的板块强度：近5日涨幅（ret5）/ 1日 / 趋势" },
							h("select", { className: "lkb-input lkb-scSelect", value: form.sector_rank, onChange: (ev) => setField("sector_rank", ev.target.value) },
								[["ret5", "近5日涨幅（ret5）"], ["ret1", "近1日涨幅"], ["trend", "趋势"]].map(([v, t]) => h("option", { key: v, value: v }, t)))),
						h(Field, { key: "ma", label: "突破均线" }, h(Seg, { value: form.ma, options: MA_OPTS, onPick: (v) => setField("ma", v), labelOf: (v) => "MA" + v })),
						h(Field, { key: "pick", label: "取几只" }, h(Seg, { value: form.max_pick, options: PICK_OPTS, onPick: (v) => setField("max_pick", v), labelOf: (v) => v + " 只" })),
					]),
					h("div", { key: "techDiv", className: "lkb-scDivider" }),
					h(
						Field,
						{ key: "tech", label: "技术信号（全部满足 · 实验）", title: "LeekBox 那套技术信号在本地引擎里的实现；勾选后「跑选股 / 跑回测」都按 AND 过滤，并各自在漏斗里单列一层" },
						h(
							"div",
							{ className: "lkb-sigGroups", style: { gridTemplateColumns: "repeat(auto-fit,minmax(118px,1fr))", gap: 6 } },
							TECH_OPTIONS.map(([k, label]) =>
								h(
									"button",
									{ key: k, type: "button", className: "lkb-chip2", "data-on": tech[k] ? "true" : "false", "aria-pressed": tech[k] ? "true" : "false", onClick: () => setTech((t) => ({ ...t, [k]: !t[k] })), style: { justifyContent: "center" } },
									h("span", { className: "lkb-chip2Dot" }),
									label
								)
							)
						)
					),
				]),

			// 进阶参数（仅回测）：全部留空 = 与基线逐位一致；只影响「跑回测」。
			h("details", { key: "adv", style: { marginTop: 2 } }, [
				h("summary", { key: "s", style: { cursor: "pointer", fontSize: 12, fontWeight: 600, color: "var(--dsw-alias-label-secondary,#5f6672)", padding: "4px 2px", userSelect: "none" } }, "进阶参数（仅回测 · 实验，留空 = 跟随基线）"),
				h("div", { key: "grid", style: { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(196px,1fr))", gap: "10px 12px", paddingTop: 10 } }, [
					...LAB_SELECTS.map((s) =>
						h(
							Field,
							{ key: s.k, label: s.label },
							h("select", { className: "lkb-input lkb-scSelect", style: { width: "100%", minWidth: 0 }, value: lab[s.k] || "", onChange: (ev) => setLab((x) => ({ ...x, [s.k]: ev.target.value })) },
								s.opts.map(([v, t]) => h("option", { key: v, value: v }, t))
							)
						)
					),
					...LAB_NUMS.map((s) =>
						h(
							Field,
							{ key: s.k, label: s.label },
							h("input", { className: "lkb-input", value: lab[s.k] || "", inputMode: "decimal", placeholder: s.ph, onChange: (ev) => setLab((x) => ({ ...x, [s.k]: ev.target.value.replace(/[^\d.\-]/g, "") })) })
						)
					),
				]),
				h("div", { key: "warn", className: "lkb-status", style: { paddingTop: 6 } }, "⚠ 只影响「跑回测」；一次只动一个参数，样本 < 30 笔时结论不可信。"),
			]),

			h("div", { key: "div", className: "lkb-scDivider" }),

			h("div", { key: "act", className: "lkb-scActions" }, [
				h("button", { key: "reset", type: "button", className: "lkb-btnGhost", onClick: reset, disabled: running }, "重置"),
				h("button", { key: "screen", type: "button", className: "lkb-runBtn", disabled: running, onClick: () => run("screen") }, running && job.kind === "screen" ? "选股中… " + elapsed + "s" : "跑选股 ▸"),
				h("button", { key: "bt", type: "button", className: "lkb-btnGhost", disabled: running, onClick: () => run("bt") }, running && job.kind === "bt" ? "回测中… " + elapsed + "s" : "跑回测"),
				running
					? h("span", { key: "run", className: "lkb-status", style: { marginLeft: "auto" } }, [
							h("span", { key: "s", className: "lkb-spinner" }),
							job.kind === "screen" ? "本地行情首跑约 1–2 分钟，算完自动出表" : "全区间回测约 1–3 分钟，可切走再回来",
						])
					: h("span", { key: "hint", className: "lkb-status", style: { marginLeft: "auto" } }, "实验副本按表单筛选，回测展示毛收益。正式 P01 计划以主流程归档为准。"),
			]),
		]),

		// ---- 结果 ----
		jobError !== "" ? h("div", { key: "err", className: "lkb-error" }, jobError) : null,
		result !== null && job.kind === "screen"
			? h("div", { key: "res", className: "lkb-resCard" }, [
					h("div", { key: "sum", className: "lkb-resSummary" }, [
						h("span", { key: "l" }, "基准日 " + (result.date || "—") + " · " + (result.market || "—") + " · 候选 " + (result.n ?? picks.length) + " 只 · 返回 " + picks.length + " 只"),
						h("span", { key: "r", className: "lkb-status" }, "按板块强度 + 板块内涨幅排序 · 点行看 K 线"),
					]),
					picks.length
						? h("table", { key: "t" }, [
								h("thead", { key: "h" }, h("tr", null, ["#", "名称", "信号日涨幅", "行业", "行业5日", "换手", "赔率", "对应ETF", "开板即弃"].map((x, i) => h("th", { key: i }, x)))),
								h("tbody", { key: "b" }, picks.map((r, i) =>
									h("tr", { key: (r.code || "") + i, onClick: (e) => openOnRow(e, onOpen, r.code, r.name) }, [
										h("td", { key: 0 }, h("span", { className: "lkb-rankNum", "data-medal": i < 3 ? String(i + 1) : void 0 }, i + 1)),
										h("td", { key: 1 }, [h("span", { key: "n", className: "lkb-name" }, r.name || "—"), h("span", { key: "c", className: "lkb-code" }, r.code || "")]),
										h("td", { key: 2, className: trend(r.pct) }, fmtPct(r.pct)),
										h("td", { key: 3 }, r.sector || "—"),
										h("td", { key: 4 }, fmtPct(r.sector5d)),
										h("td", { key: 5 }, r.turnover === null || r.turnover === void 0 ? "—" : fmt(r.turnover, 1) + "%"),
										h("td", { key: 6 }, r.rr === null || r.rr === void 0 ? "—" : fmt(r.rr, 2)),
										h("td", { key: 7 }, r.etf || "—"),
										h("td", { key: 8 }, fmt(r.abort)),
									])
								)),
							])
						: h("div", { key: "empty", className: "lkb-emptyState", style: { padding: "16px 0 6px" } }, [
							h("div", { key: "i", className: "lkb-emptyIcon" }, "🫥"),
							h("div", { key: "t" }, "没有符合当前约束的标的"),
						]),
						// 漏斗：把每一层「通过多少只」直接画出来（数据来自后端 --funnel-out 的压缩结果）。
						result.funnel || gates.length
							? h(FunnelCard, { key: "funnel", funnel: result.funnel, gates })
							: null,
						// 没有漏斗数据的老服务端（或漏斗被跳过）才退回静态提示。
						!picks.length && !result.funnel && !gates.length
							? h("div", { key: "hint", style: { fontSize: 11.5, lineHeight: 1.7, color: "var(--dsw-alias-label-tertiary,#a2a7b3)", padding: "0 2px 6px" } }, [
								h("div", { key: "a" }, "0 只通常卡在数值之外的固定条件（调低涨幅/量比也放不出来）："),
								h("div", { key: "b" }, "① 行业要站上自身 MA7，且近 20 日上涨日成交量 > 下跌日；"),
								h("div", { key: "c" }, "② 个股当日要上穿 MA7（默认涨 >6%、量 >1.2×5 日均量）且收盘 > MA28；"),
								h("div", { key: "d" }, "③ 自板块近一年低点的涨幅 ≥ 0（不能是还在下跌趋势里的反弹）。"),
						])
							: null,
						])
			: null,
		result !== null && job.kind === "bt"
			? h("div", { key: "btres", className: "lkb-resCard" }, [
					h("div", { key: "sum", className: "lkb-resSummary" }, [
						h("span", { key: "l" }, "回测" + (result.last_date ? " · 截至 " + result.last_date : "") + " · " + (result.n ?? 0) + " 笔"),
						h("span", { key: "r", className: "lkb-status" }, "实验室回测 · 毛收益 · " + summaryText(form, techCount)),
					]),
					h("div", { key: "kpi", style: { display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 10 } }, [
						h(Kpi, { key: "cum", label: "累计收益", value: fmtPct(result.cum), tone: (result.cum || 0) >= 0 ? "#e03131" : "#0f9d6e" }),
						h(Kpi, { key: "mdd", label: "最大回撤", value: fmtPct(result.mdd), tone: "#0f9d6e" }),
						h(Kpi, { key: "win", label: "胜率", value: result.win == null ? "—" : fmt(result.win, 1) + "%" }),
						h(Kpi, { key: "n", label: "交易笔数", value: String(result.n ?? "—") }),
					]),
					Object.keys(byYear).length
						? h("table", { key: "year" }, [
								h("thead", { key: "h" }, h("tr", null, ["年份", "笔数", "收益"].map((x, i) => h("th", { key: i }, x)))),
								h("tbody", { key: "b" }, Object.keys(byYear).sort().map((y) =>
									h("tr", { key: y, style: { cursor: "default" } }, [
										h("td", { key: 0 }, y),
										h("td", { key: 1 }, String((byYear[y] && byYear[y].n) ?? "—")),
										h("td", { key: 2, className: trend(byYear[y] && byYear[y].pnl_pct) }, fmtPct(byYear[y] && byYear[y].pnl_pct)),
									])
								)),
							])
						: null,
				])
			: null,
	]);
}
