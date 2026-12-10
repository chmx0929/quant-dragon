// 策略页渲染冒烟测试（无浏览器、无真 React）。
//
// 存在的理由：策略页是纯前端拼装的一屏约束面板，最容易坏的地方不是算法而是
// 「点一下预设 → 摘要跟着变 → 点跑选股 → 结果表出来」这条渲染链路。真 React
// 不在本仓依赖里，这里用 esbuild 把 src/client/strategy-tab.js 打成可 import
// 的 ESM，把 react 换成下面的迷你 hooks 运行时，然后按用户的真实点击路径走一遍。
//
// 断言：
//   1. 首屏三层约束 + 预设 + 两个动作按钮齐全（不用滚动就能看全）；
//   2. 点「宽松」→ 预设高亮与「当前约束」摘要同步更新；
//   3. 点「跑选股」→ POST 到 /api/quantdragon/lab/screen，拿到 picks 后渲染结果表；
//   4. 失败时把服务端/网络错误渲染成红色提示，而不是空白。
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";

const dir = mkdtempSync(join(tmpdir(), "quantbox-strategy-tab-"));
let fail = 0;
const check = (name, ok, note) => {
	if (!ok) fail++;
	console.log((ok ? "PASS" : "FAIL") + "  " + name + (note === void 0 || note === "" ? "" : "  — " + note));
};

const stubPath = join(dir, "react-stub.mjs");
const stubSource = [
	"const host = () => globalThis.__STRATEGY_TEST_HOST__;",
	"export const createElement = (type, props, ...children) => host().h(type, props, children);",
	"export const useState = (init) => host().useState(init);",
	"export const useEffect = (fn, deps) => host().useEffect(fn, deps);",
	"export const useRef = (init) => host().useRef(init);",
	"export const useCallback = (fn) => fn;",
	"export const createRoot = () => ({ render() {}, unmount() {} });",
	"",
].join("\n");
writeFileSync(stubPath, stubSource, "utf8");

const outfile = join(dir, "strategy-tab.mjs");
await build({
	entryPoints: [fileURLToPath(new URL("./src/client/strategy-tab.js", import.meta.url))],
	outfile,
	bundle: true,
	format: "esm",
	platform: "browser",
	target: "esnext",
	alias: { react: stubPath, "react-dom/client": stubPath },
	logLevel: "silent",
});

// ---- 迷你 hooks 运行时 --------------------------------------------------
const cells = [];
let hookIndex = 0;
let pendingEffects = [];
const cleanups = [];
const host = {
	h(type, props, children) {
		const p = { ...(props === null || props === void 0 ? {} : props) };
		if (children.length === 1) p.children = children[0];
		else if (children.length > 1) p.children = children;
		return { type, props: p };
	},
	useState(initial) {
		const i = hookIndex++;
		if (!(i in cells)) cells[i] = initial;
		return [
			cells[i],
			(next) => {
				cells[i] = typeof next === "function" ? next(cells[i]) : next;
				render();
			},
		];
	},
	useEffect(fn, deps) {
		const i = hookIndex++;
		const prev = cells[i];
		const changed =
			prev === void 0 ||
			deps === void 0 ||
			prev.deps === void 0 ||
			deps.length !== prev.deps.length ||
			deps.some((d, k) => d !== prev.deps[k]);
		if (!changed) return;
		if (prev !== void 0 && typeof prev.cleanup === "function") prev.cleanup();
		cells[i] = { deps };
		pendingEffects.push(fn);
	},
	useRef(initial) {
		const i = hookIndex++;
		if (!(i in cells)) cells[i] = { current: initial };
		return cells[i];
	},
};
globalThis.__STRATEGY_TEST_HOST__ = host;

const { StrategyTab } = await import(pathToFileURL(outfile).href);

let tree = null;
function render() {
	hookIndex = 0;
	pendingEffects = [];
	tree = StrategyTab({ onOpen: () => {} });
	const effects = pendingEffects;
	pendingEffects = [];
	for (const fn of effects) {
		const cleanup = fn();
		if (typeof cleanup === "function") cleanups.push(cleanup);
	}
}

// ---- 树工具 ------------------------------------------------------------
function walk(node, out) {
	if (node === null || node === void 0 || node === false || node === true) return out;
	if (Array.isArray(node)) {
		for (const n of node) walk(n, out);
		return out;
	}
	if (typeof node === "string" || typeof node === "number") {
		out.push({ text: String(node) });
		return out;
	}
	if (typeof node.type === "function") {
		walk(node.type(node.props === void 0 ? {} : node.props), out);
		return out;
	}
	out.push(node);
	walk(node.props === void 0 ? void 0 : node.props.children, out);
	return out;
}
const nodes = () => walk(tree, []);
function textOf(node) {
	if (node === null || node === void 0 || node === false) return "";
	if (typeof node === "string" || typeof node === "number") return String(node);
	if (Array.isArray(node)) return node.map(textOf).join("");
	if (typeof node === "object") {
		// 函数组件（Layer/Field/Switch…）必须展开才能取到它们渲染出来的文字。
		if (typeof node.type === "function") return textOf(node.type(node.props === void 0 ? {} : node.props));
		return textOf(node.props === void 0 ? void 0 : node.props.children);
	}
	return "";
}
const pageText = () => textOf(tree);
function findClickable(label) {
	return nodes().find((n) => n && n.props && typeof n.props.onClick === "function" && textOf(n).trim() === label);
}
const click = (label) => {
	const node = findClickable(label);
	if (node === void 0) throw new Error("找不到可点击节点：" + label);
	node.props.onClick({ target: { closest: () => null } });
};

// ---- 1. 首屏结构 --------------------------------------------------------
render();
const first = pageText();
for (const label of ["策略实验室", "① 大盘", "② 板块", "③ 个股", "跑选股 ▸", "跑回测", "当前约束", "默认", "宽松", "严格",
	"① 大盘 · 市场", "排除 ST/退", "排除创业板", "排除科创板", "排除北交所", "上市 ≥ N 个交易日", "上证成交额 ≥ N 亿",
	"技术信号（全部满足 · 实验）", "MACD金叉", "进阶参数（仅回测 · 实验，留空 = 跟随基线）", "买入形态",
	"换手率 %", "最小赔率（压力/支撑）"]) {
	check("首屏有「" + label + "」", first.includes(label));
}
check("默认摘要=涨幅 6–99%", first.includes("涨幅 6–99%"), first.slice(0, 120));
check("三层约束一屏内（没有 iframe）", !nodes().some((n) => n && n.type === "iframe"));

// ---- 2. 预设切换 --------------------------------------------------------
click("宽松");
const loose = pageText();
check("点「宽松」后摘要变成 3–99%", loose.includes("涨幅 3–99%"), loose.slice(0, 160));
check("点「宽松」后量比下限变 1.0", loose.includes("量比 ≥1.0"));
check("点「宽松」后取 3 只", loose.includes("3 只"));
check("预设高亮跟随（宽松 data-active）", nodes().some((n) => n && n.props && n.props["data-active"] === "true" && textOf(n).trim() === "宽松"));

// ---- 2b. 市场范围开关 ---------------------------------------------------
check("默认市场范围=仅主板", loose.includes("仅主板"), loose.slice(-140));
click("排除创业板");
const noCyb = pageText();
check("取消「排除创业板」后摘要变 除ST/除科创/除北交", noCyb.includes("除ST/除科创/除北交"), noCyb.slice(-140));
check("「排除创业板」chip 变未选中", nodes().some((n) => n && n.props && n.props["data-on"] === "false" && textOf(n).trim() === "排除创业板"));

// ---- 3. 跑选股 ----------------------------------------------------------
const calls = [];
globalThis.fetch = async (url, init) => {
	calls.push({ url: String(url), init });
	return {
		ok: true,
		status: 200,
		json: async () => ({
			ok: true,
			date: "20261201",
			market: "牛市",
			n: 1,
			picks: [{ code: "sh600000", name: "浦发银行", pct: 6.5, sector: "银行", sector5d: 1.2, etf: "银行ETF", abort: 11.23, turnover: 6.2, rr: 1.85 }],
			market_gates: [
					{ key: "amt", label: "上证成交额 ≥ 5000 亿", value: 8354, detail: "实际 8354 亿", threshold: 5000, pass: true },
					{ key: "ma", label: "上证收盘 ≥ MA7", value: 3667.76, ma: 3567.84, detail: "上证 3667.76 / MA7 3567.84", threshold: 7, pass: true },
				],
			funnel: {
				date: "20261201",
				market: "牛市",
				universe: 5777,
				survivors: 1,
				stages: [
					{ stage: "S3", label: "板块站上自身 MA7", cut: 659, remain: 4898 },
					{ stage: "S4", label: "板块近20日上涨日量能 > 下跌日", cut: 3148, remain: 1750 },
					{ stage: "S18", label: "今日上穿 MA7（昨收 ≤ MA7、今收 > MA7）", cut: 1230, remain: 36 },
				],
			},
		}),
	};
};
render();
click("MACD金叉");
click("跑选股 ▸");
await new Promise((r) => setTimeout(r, 20));
check("跑选股打到 lab/screen", calls.length === 1 && calls[0].url === "/api/quantdragon/lab/screen", calls.map((c) => c.url).join(","));
const sent = calls.length ? JSON.parse(calls[0].init.body) : {};
check("提交体带三层约束", sent.pct_min === 3 && sent.vol_ratio_min === 1 && sent.max_pick === 3 && sent.ma_period === 7, JSON.stringify(sent));
check("提交体带市场范围开关", sent.exclude_st === 1 && sent.exclude_cyb === 0 && sent.exclude_kcb === 1 && sent.exclude_bj === 1, JSON.stringify(sent));
check("提交体带次新过滤天数", sent.min_list_days === 0, JSON.stringify(sent.min_list_days));
check("提交体带大盘成交额约束", sent.market_amt_min_yi === 0, JSON.stringify(sent.market_amt_min_yi));
check("提交体带大盘闸门均线周期", sent.market_ma === 7 && sent.market_gate === "on", JSON.stringify({ market_ma: sent.market_ma, market_gate: sent.market_gate }));
check("提交体带技术信号（AND）", Array.isArray(sent.tech) && sent.tech.length === 1 && sent.tech[0] === "macdGold", JSON.stringify(sent.tech));
check("提交体带进阶参数对象", sent.lab !== null && typeof sent.lab === "object", JSON.stringify(sent.lab));
check("换手率留空时不下发", !("turn_min" in sent) && !("turn_max" in sent), JSON.stringify({ min: sent.turn_min, max: sent.turn_max }));
check("最小赔率默认 0（不限）", sent.min_rr === 0, JSON.stringify(sent.min_rr));
check("结果表带换手与赔率列", pageText().includes("6.2%") && pageText().includes("1.85"), pageText().slice(-160));
const afterRun = pageText();
check("结果表渲染出股票", afterRun.includes("浦发银行") && afterRun.includes("基准日 20261201"), afterRun.slice(-160));
check("漏斗卡按「通过多少只」显示", afterRun.includes("漏斗 · 入池 5777 只 → 逐层通过 → 最终 1 只") && afterRun.includes("板块站上自身 MA7") && afterRun.includes("1750 只通过"), afterRun.slice(-240));
check("漏斗标签是正向条件（不再写剔除原因）", afterRun.includes("板块近20日上涨日量能 > 下跌日") && !afterRun.includes("−3148") && !afterRun.includes("≤ 跌量"), afterRun.slice(-240));
check("漏斗标注了面板不可调的「固定」层", afterRun.includes("标「固定」的是策略内置条件") && afterRun.includes("板块站上自身 MA7固定"), afterRun.slice(-200));
check("两条大盘闸门都渲染并通过", afterRun.includes("上证成交额 ≥ 5000 亿") && afterRun.includes("上证收盘 ≥ MA7") && afterRun.includes("上证 3667.76 / MA7 3567.84") && afterRun.includes("（通过）"));

// ---- 3b. 大盘量能闸门拦下 -------------------------------------------------
globalThis.fetch = async () => ({
	ok: true,
	status: 200,
	json: async () => ({
		ok: true,
		date: "20261202",
		market: "熊市",
		n: 0,
		picks: [],
		market_gates: [{ key: "ma", label: "上证收盘 ≥ MA60", value: 3667.76, ma: 3731.21, detail: "上证 3667.76 / MA60 3731.21", threshold: 60, pass: false }],
		funnel: null,
	}),
});
render();
click("跑选股 ▸");
await new Promise((r) => setTimeout(r, 20));
const gated = pageText();
check("大盘闸门未达标时提示当日空仓", gated.includes("上证收盘 ≥ MA60") && gated.includes("未达标 → 当日空仓"), gated.slice(-200));
check("量能闸门拦下时不显示逐层漏斗", !gated.includes("逐层通过"));

// ---- 4. 失败路径 --------------------------------------------------------
globalThis.fetch = async () => ({
	ok: false,
	status: 500,
	json: async () => ({ ok: false, error: "python 挂了" }),
});
render();
click("跑回测");
await new Promise((r) => setTimeout(r, 20));
check("失败时显示服务端错误", pageText().includes("python 挂了"));

// ---- 5. 与当前主系统 v7 对齐（2026-12-10） ------------------------------
const tabSrc = readFileSync(fileURLToPath(new URL("./src/client/strategy-tab.js", import.meta.url)), "utf8");
const beSrc = readFileSync("E:/quant-dragon/dsh-plugin-v2/lib/quant-backend.js", "utf8");
check("默认排序 = 板块内最强（insec）", /rank: "insec"/.test(tabSrc));
check("默认板块门槛 = 3%", /sector_gate_pct: "3"/.test(tabSrc));
check("默认尾盘过滤 = 0.5%", /tail30_max: "0.5"/.test(tabSrc));
check("默认二次上车 = 0（关闭）", /second_entry_days: "0"/.test(tabSrc));
check("表单有尾盘/二次上车输入", tabSrc.includes("尾盘30分") && tabSrc.includes("二次上车（日）"));
check("后端透传 tail30 / 二次上车 / insec", beSrc.includes('"--tail30-max"') && beSrc.includes('"--second-entry-days"') && beSrc.includes('String(b.rank || "insec")'));
check("后端回测用最新行情缓存", /function latestMarketx/.test(beSrc));

for (const fn of cleanups.splice(0)) fn();
rmSync(dir, { recursive: true, force: true });
console.log(fail === 0 ? "\n✅ 策略页渲染链路完好" : "\n❌ " + fail + " 项失败");
process.exit(fail === 0 ? 0 : 1);
