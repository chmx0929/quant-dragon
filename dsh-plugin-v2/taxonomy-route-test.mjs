// 个股所属行业/板块/概念路由的回归测试。
//
// 背景（2026-12-03）：taxonomy 快照的键是 tushare 形式（600519.SH），
// 前端传的是 normalizeCode 后的 sh600519 → 直接对查 100% 404，详情页显示
// 「无所属行业/板块/概念」。这里把几套代码格式都钉住。
import { EventEmitter } from "node:events";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dshHome = mkdtempSync(join(tmpdir(), "qb-taxonomy-test-"));
const mod = await import("./lib/index.js");
const routes = mod.makeRoutes({}, { dshHome, logger: { warn: () => {} } });
const stockRoute = routes.find((r) => r.path === "/api/quantbox/taxonomy/stock");
const boardRoute = routes.find((r) => r.path === "/api/quantbox/taxonomy/board");

let fail = 0;
const check = (name, ok, note = "") => {
	if (!ok) fail++;
	console.log((ok ? "PASS" : "FAIL") + "  " + name + (note === "" ? "" : "  — " + note));
};

class FakeReq extends EventEmitter {
	constructor(url) {
		super();
		this.method = "GET";
		this.url = url;
		this.headers = { host: "127.0.0.1:50544" };
		this.socket = { remoteAddress: "127.0.0.1" };
	}
	[Symbol.asyncIterator]() {
		return { next: async () => ({ value: void 0, done: true }) };
	}
}
function call(route, url) {
	return new Promise((resolve) => {
		let buf = "";
		const res = {
			status: 0,
			writeHead(s) { this.status = s; },
			end(t) { if (t) buf += String(t); resolve({ status: this.status, body: buf }); },
		};
		route.handler(new FakeReq(url), res);
	});
}

for (const c of ["sh600519", "600519.SH", "000001", "sz300628"]) {
	const r = await call(stockRoute, "/api/quantbox/taxonomy/stock?code=" + encodeURIComponent(c));
	const j = JSON.parse(r.body);
	check(c + " 能拿到行业/概念", r.status === 200 && j.ok === true && !!j.industry && Array.isArray(j.concepts) && j.concepts.length > 0,
		r.status + " " + (j.industry ? j.industry.name : j.error));
}

// 涨跌幅：应带 live 标记（实时重算成功则 true；上游不通时退回快照值 false，不判失败）
{
	const r = await call(stockRoute, "/api/quantbox/taxonomy/stock?code=sh600519");
	const j = JSON.parse(r.body);
	check("行业涨跌幅带实时标记", typeof j.industry.changePct === "number" && typeof j.industry.live === "boolean",
		"changePct=" + j.industry.changePct + " live=" + j.industry.live);
	check("概念涨跌幅带实时标记", (j.concepts || []).every((b) => typeof b.changePct === "number" || b.changePct === null),
		"concepts=" + (j.concepts || []).length);
}

const bad = await call(stockRoute, "/api/quantbox/taxonomy/stock?code=sh999999");
check("不存在的代码返回 404", bad.status === 404, String(bad.status));

const b = await call(boardRoute, "/api/quantbox/taxonomy/board?key=" + encodeURIComponent("ind:白酒"));
const bj = JSON.parse(b.body);
check("板块成分可查", b.status === 200 && Array.isArray(bj.members) && bj.members.length > 0, b.status + " members=" + (bj.members || []).length);

rmSync(dshHome, { recursive: true, force: true });
console.log(fail === 0 ? "\n✅ taxonomy 路由正常" : "\n❌ " + fail + " 项失败");
process.exit(fail === 0 ? 0 : 1);
