const assert = require("node:assert/strict");
const renderer = require("../miniprogram/utils/ai_artifacts");

const markdown = [
  "## 本周经营判断",
  "销售额 **上涨 12%**，但 `牛角包` 报损偏高。",
  "",
  "- [ ] 下调晚间备货",
  "- [x] 检查昨日库存",
  "",
  "| 商品 | 实收 | 报损率 |",
  "| --- | ---: | ---: |",
  "| 牛角包 | ¥2,480 | 6.2% |",
  "",
  "```chart",
  JSON.stringify({ type: "bar", title: "品类实收", labels: ["现烤", "西点"], series: [{ name: "实收", values: [12400, 8600] }] }),
  "```",
  "",
  "```metrics",
  JSON.stringify([{ label: "本周实收", value: "¥3.2万", change: "+14.2%", trend: "up" }]),
  "```",
].join("\n");

const blocks = renderer.parseMessage(markdown);
assert.equal(blocks[0].type, "heading");
assert.equal(blocks[1].type, "paragraph");
assert.match(blocks[1].html, /<strong>上涨 12%<\/strong>/);
assert.match(blocks[1].html, /<code>牛角包<\/code>/);

const tasks = blocks.find((block) => block.type === "list");
assert.equal(tasks.kind, "task");
assert.equal(tasks.items[1].checked, true);

const table = blocks.find((block) => block.type === "table");
assert.deepEqual(table.head.map((cell) => cell.html), ["商品", "实收", "报损率"]);
assert.equal(table.rows[0].cells[0].html, "牛角包");
assert.ok(table.minWidth >= 560);

const chart = blocks.find((block) => block.type === "chart");
assert.equal(chart.chart.type, "bar");
assert.equal(chart.chart.items[0].heightStyle, "height:100%");

const metrics = blocks.find((block) => block.type === "metrics");
assert.equal(metrics.items[0].trend, "up");

const line = renderer.normalizeChart({ type: "line", labels: ["一", "二", "三"], series: [{ values: [3, 8, 5] }] });
assert.equal(line.points.length, 3);
assert.equal(line.segments.length, 2);

const raw = renderer.parseMessage('```echarts\n{"title":{"text":"走势"},"xAxis":{"data":["一","二"]},"series":[{"type":"line","data":[2,5]}]}\n```');
assert.equal(raw[0].chart.type, "line");

const escaped = renderer.parseMessage("<script>alert(1)</script>")[0].html;
assert.doesNotMatch(escaped, /<script>/);

console.log("ai_miniprogram_artifacts tests passed");
