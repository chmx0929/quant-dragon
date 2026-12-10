// 博主页（微博/知乎/B站/贴吧）回归测试。
//
// 数据链路：artifacts/* → 插件 /api/quantbox/bloggers → bloggers-tab.js 渲染。
// 这里做两件事：
//   1) 源码级接线检查（panel TABS / API 映射 / 路由 / 组件章节），防止改标签时漏接线；
//   2) 进程内直接调路由，校验返回结构与关键字段（不依赖浏览器与真 React）。
import { readFileSync } from "node:fs";
import { EventEmitter } from "node:events";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const ROOT = "E:/quant-dragon/vendor/dsh-leekbox/src/client";
let fail = 0;
const check = (name, ok, note = "") => {
	if (!ok) fail++;
	console.log((ok ? "PASS" : "FAIL") + "  " + name + (note === "" ? "" : "  — " + note));
};
const src = (p) => readFileSync(p, "utf8");

const tab = src(join(ROOT, "bloggers-tab.js"));
check("组件导出 BloggersTab", /export function BloggersTab/.test(tab));
for (const word of ["微博", "知乎", "B 站", "贴吧", "博主胜率榜", "每日共识票", "高赞长文"]) {
	check("章节包含「" + word + "」", tab.includes(word));
}

const panel = src(join(ROOT, "panel.js"));
check("panel 导入 BloggersTab", /import \{ BloggersTab \}/.test(panel));
check("TABS 含 bloggers", /\{ key: "bloggers", label: "博主" \}/.test(panel));
check("panel 渲染分支", /tab === "bloggers"/.test(panel));

const core = src(join(ROOT, "core.js"));
check("API 映射 bloggers", /bloggers: "\/api\/quantbox\/bloggers"/.test(core));

const host = src("E:/quant-dragon/dsh-plugin-v2/lib/index.js");
check("host 路由 bloggers", /bloggers: "\/api\/quantbox\/bloggers"/.test(host));
check("host 快照函数", /function bloggersSnapshot\(/.test(host));

// ---- 路由返回结构 ----
const dshHome = mkdtempSync(join(tmpdir(), "qb-bloggers-test-"));
const mod = await import(pathToFileURL(join("E:/quant-dragon/dsh-plugin-v2/lib/index.js")));
const routes = mod.makeRoutes({}, { dshHome, logger: { warn: () => {} } });
const route = routes.find((r) => r.path === "/api/quantbox/bloggers");
class FakeReq extends EventEmitter {
	constructor(url) { super(); this.method = "GET"; this.url = url; this.headers = { host: "127.0.0.1" }; this.socket = { remoteAddress: "127.0.0.1" }; }
	[Symbol.asyncIterator]() { return { next: async () => ({ value: void 0, done: true }) }; }
}
const res = await new Promise((resolve) => {
	let buf = "";
	const r = { status: 0, writeHead(s) { this.status = s; }, end(t) { if (t) buf += String(t); resolve({ status: this.status, body: buf }); } };
	route.handler(new FakeReq("/api/quantbox/bloggers"), r);
});
const j = JSON.parse(res.body);
check("路由 200 且 ok", res.status === 200 && j.ok === true, String(res.status));
check("平台数 4", Array.isArray(j.platforms) && j.platforms.length === 4);
check("微博有可评估样本", (j.weibo && j.weibo.n_eval) > 0, String(j.weibo && j.weibo.n_eval));
check("博主榜非空", Array.isArray(j.bloggers) && j.bloggers.length > 0);
check("B站热门非空", Array.isArray(j.bili) && j.bili.length > 0);
check("知乎高赞非空", Array.isArray(j.zhihu) && j.zhihu.length > 0);
check("关键词非空", Array.isArray(j.keywords) && j.keywords.length > 0);

rmSync(dshHome, { recursive: true, force: true });
console.log(fail === 0 ? "\n✅ 博主页数据链路完好" : "\n❌ " + fail + " 项失败");
process.exit(fail === 0 ? 0 : 1);
