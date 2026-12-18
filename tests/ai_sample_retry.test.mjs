import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

test("sample requests and manual retry remain bound to the displayed sample", async () => {
  const handlers = [];
  globalThis.document = {
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: (tag) => ({
      appendChild(child) { child.parentElement = this; },
      remove() {},
      addEventListener(type, handler) { if (tag === "button" && type === "click") handlers.push(handler); },
    }),
  };
  globalThis.localStorage = {
    getItem: () => JSON.stringify([{ id:"existing", messages:[{role:"assistant",content:"legacy live history"}] }]),
    setItem() {},
  };
  const ai = createRequire(import.meta.url)("../web_dashboard/ai.js");
  const requests = [];
  globalThis.fetch = async (_, options) => {
    requests.push(JSON.parse(options.body));
    return {ok:false,status:403,json:async()=>({error:"force manual retry"})};
  };
  const sample = {snapshotId:"sample-a",meta:{range:"2026-07",sourceKind:"bundled_sample"}};
  const live = {snapshotId:"live-b",meta:{range:"2026-07",sourceKind:"pospal_live"}};
  globalThis.DashboardState = {payload:sample};
  await ai.ask("样例订单？");
  assert.deepEqual(requests[0].history, [], "the request must not contain prior live answers");
  const retryClick = handlers[0];
  globalThis.DashboardState.payload = live;
  await retryClick();
  assert.equal(requests[1].snapshotId, "sample-a", "retry after switching views must remain a sample request");
  assert.deepEqual(requests[1].history, []);
  await ai.ask("正式订单？");
  assert.equal(requests[2].snapshotId, "live-b");
  assert.deepEqual(requests[2].history, [{role:"assistant",content:"legacy live history"}]);
});

test("same-snapshot follow-ups keep sample history, and later live requests omit it", async () => {
  const ai = createRequire(import.meta.url)("../web_dashboard/ai.js");
  ai.newSession();
  const requests = [];
  globalThis.fetch = async (_, options) => {
    requests.push(JSON.parse(options.body));
    const text = 'data: {"token":"只引用样例"}\n\ndata: [DONE]\n\n';
    return {ok:true,body:new ReadableStream({start(controller){
      controller.enqueue(new TextEncoder().encode(text));
      controller.close();
    }})};
  };
  globalThis.DashboardState = {sampleMode:true,payload:{snapshotId:"sample-c",meta:{range:"2026-07",sourceKind:"bundled_sample"}}};
  await ai.ask("样例订单？");
  await ai.ask("那客单价呢？");
  assert.deepEqual(requests[1].history, [
    {role:"user",content:"样例订单？"},{role:"assistant",content:"只引用样例"},
  ]);
  globalThis.DashboardState = {sampleMode:false,payload:{snapshotId:"live-d",meta:{range:"2026-07"}}};
  await ai.ask("那正式数据呢？");
  assert.deepEqual(requests[2].history, []);
});

test("sample retry during loading cannot fall back to a later live dashboard", async () => {
  const handlers = [];
  const doc = globalThis.document;
  const make = doc.createElement;
  doc.createElement = (tag) => {
    const element = make(tag);
    if (tag === "button") element.addEventListener = (_, callback) => handlers.push(callback);
    return element;
  };
  const ai = createRequire(import.meta.url)("../web_dashboard/ai.js");
  ai.newSession();
  const requests=[];
  globalThis.fetch = async (_,options) => { requests.push(options.body); throw new Error("unexpected chat"); };
  globalThis.DashboardState = {sampleMode:true,payload:null};
  await ai.ask("加载完告诉我样例营业额");
  globalThis.DashboardState = {sampleMode:false,payload:{snapshotId:"live-e",meta:{range:"2026-07"}}};
  await handlers[0]();
  assert.equal(requests.length,0);
  doc.createElement = make;
});
