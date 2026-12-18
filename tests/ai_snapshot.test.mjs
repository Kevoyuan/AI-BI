// Test the real ask/retry path without loading any model or dashboard service.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const ai = createRequire(import.meta.url)("../web_dashboard/ai.js");
const sent = [];
globalThis.fetch = async (_, options) => {
  sent.push(JSON.parse(options.body));
  if (sent.length === 1) {
    globalThis.DashboardState.payload = { meta: { range: "2026-03-08" }, snapshotId: "B" };
    throw new TypeError("transient connection failure");
  }
  return { ok: false, status: 409, json: async () => ({ code: "snapshot_expired", error: "请刷新看板" }) };
};
globalThis.DashboardState = { payload: { meta: { range: "2026-03-07" }, snapshotId: "A" } };
await ai.ask("这一天的营收？");
assert.deepEqual(sent.map(r => [r.snapshotId, r.range]), [
  ["A", "2026-03-07"], ["A", "2026-03-07"],
]);
globalThis.DashboardState = { payload: { status: "building" } };
await ai.ask("still loading");
assert.equal(sent.length, 2, "a 202/empty dashboard must not issue an unscoped chat");
console.log("ok: original snapshot retained across retries; no unscoped chat during loading");
