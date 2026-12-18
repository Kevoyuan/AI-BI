import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const src = readFileSync("web_dashboard/app.js", "utf8");
const first = src.indexOf("async function loadRevenueDiagnosis(");
const last = src.indexOf("function setLoading(", first);

function moduleWith(fetch, snapshotId = "fixture") {
  assert.ok(first >= 0 && last > first, "diagnosis functions are present");
  const ctx = {
    els: { diagnosis: { innerHTML: "" } },
    state: { payload: { snapshotId } }, fetch, t: String,
    window: {}, Intl, URLSearchParams, encodeURIComponent,
    escapeHtml: v => String(v).replaceAll("<", "&lt;"),
  };
  vm.runInNewContext(src.slice(first, last), ctx);
  return ctx;
}

function report(id) {
  return {
    snapshotId: id, status: "ready", currency: "CNY",
    comparison: {
      baseline: { dateFrom: "2026-07-01", dateTo: "2026-07-15" },
      current: { dateFrom: "2026-07-17", dateTo: "2026-07-31" },
    },
    metrics: {
      baseline: { revenue: 100, orders: 10, avgTicket: 10 },
      current: { revenue: 240, orders: 20, avgTicket: 12 },
    },
    change: { revenue: 140, orders: 10, avgTicket: 2 },
    drivers: { orders: 110, avgTicket: 30, primary: "orders" },
  };
}

test("diagnosis asks for the visible snapshot and renders checkable dates and arithmetic", async () => {
  const calls = [];
  const ctx = moduleWith(async (url) => {
    calls.push(url);
    return { ok: true, json: async () => report("fixture") };
  });
  await ctx.loadRevenueDiagnosis("fixture");
  assert.deepEqual(calls, ["/api/dashboard/diagnosis?snapshotId=fixture"]);
  const html = ctx.els.diagnosis.innerHTML;
  assert.match(html, /主要来自订单量变化/);
  assert.match(html, /2026-07-01.*2026-07-15/);
  assert.match(html, /2026-07-17.*2026-07-31/);
  assert.match(html, /110[.]00/);
  assert.match(html, /30[.]00/);
  assert.match(html, /不是因果结论/);
  assert.match(html, /<details>/);
});

test("old diagnosis response may not overwrite newer dashboard snapshot", async () => {
  let finish;
  const ctx = moduleWith(() => new Promise(resolve => { finish = resolve; }), "old");
  const pending = ctx.loadRevenueDiagnosis("old");
  ctx.state.payload = { snapshotId: "new" };
  ctx.els.diagnosis.innerHTML = "new pending";
  finish({ ok: true, json: async () => report("old") });
  await pending;
  assert.equal(ctx.els.diagnosis.innerHTML, "new pending");
});

test("unavailable comparison and expired snapshot do not show fabricated drivers", async () => {
  const ctx = moduleWith(async () => ({
    ok: true, json: async () => ({ status: "unavailable", snapshotId: "fixture", reason: "zero_orders" }),
  }));
  await ctx.loadRevenueDiagnosis("fixture");
  assert.match(ctx.els.diagnosis.innerHTML, /暂无可比数据|没有订单/);
  assert.doesNotMatch(ctx.els.diagnosis.innerHTML, /主要来自/);
  ctx.fetch = async () => ({ ok: false, status: 409, json: async () => ({ code: "snapshot_expired" }) });
  await ctx.loadRevenueDiagnosis("fixture");
  assert.match(ctx.els.diagnosis.innerHTML, /请刷新看板/);
});
