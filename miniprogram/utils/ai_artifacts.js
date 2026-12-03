/**
 * AI 回答的轻量结构化渲染器。
 *
 * 小程序 rich-text 只负责安全的行内 Markdown；表格、图表和经营工件都转换为
 * 原生 WXML 可直接循环的数据，避免把整段回答当作一块 pre-wrap 文本。
 */

const ARTIFACT_TYPES = [
  "chart", "echarts", "metrics", "kpi", "checklist", "action", "compare", "diff", "callout", "alert",
];

const COLORS = ["#8b5d20", "#3f755f", "#a34e3c", "#4a6b8a"];

function escapeHtml(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function inlineMarkdown(value) {
  let html = escapeHtml(value);
  html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
  html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/__([^_]+)__/g, "<strong>$1</strong>");
  html = html.replace(/(^|[^*])\*([^*]+)\*/g, "$1<em>$2</em>");
  html = html.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2">$1</a>');
  return html;
}

function safeJson(text) {
  try {
    return JSON.parse(String(text || "").trim());
  } catch (_) {
    return null;
  }
}

function number(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

function formatNumber(value) {
  const n = number(value);
  const abs = Math.abs(n);
  if (abs >= 10000) return `${(n / 10000).toFixed(abs >= 100000 ? 0 : 1)}万`;
  if (abs >= 1000) return n.toLocaleString("zh-CN", { maximumFractionDigits: 1 });
  return String(Math.round(n * 10) / 10);
}

function normalizeRawEcharts(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const series = Array.isArray(raw.series) ? raw.series : [];
  if (!series.length) return null;
  const first = series[0] || {};
  const axis = raw.xAxis && !Array.isArray(raw.xAxis) ? raw.xAxis : (Array.isArray(raw.xAxis) ? raw.xAxis[0] : null);
  const labels = axis && Array.isArray(axis.data) ? axis.data : [];
  const typeMap = { bar: "bar", line: "line", pie: "pie", scatter: "scatter", gauge: "gauge" };
  const type = typeMap[first.type] || "bar";
  if (type === "pie") {
    return {
      type,
      title: raw.title && raw.title.text,
      labels: first.data.map((item) => (item && typeof item === "object" ? item.name : "")),
      series: [{ name: first.name || "占比", values: first.data.map((item) => (item && typeof item === "object" ? item.value : item)) }],
    };
  }
  return {
    type,
    title: raw.title && raw.title.text,
    labels,
    series: series.slice(0, 2).map((item) => ({ name: item.name || "数据", values: item.data || [] })),
  };
}

function lineGeometry(values) {
  const nums = values.map(number);
  const max = Math.max.apply(null, nums.concat([0]));
  const min = Math.min.apply(null, nums.concat([0]));
  const range = max - min || 1;
  const points = nums.map((value, index) => {
    const x = nums.length <= 1 ? 50 : 4 + (index / (nums.length - 1)) * 92;
    const y = 88 - ((value - min) / range) * 76;
    return { x, y, value, valueText: formatNumber(value), style: `left:${x}%;top:${y}%` };
  });
  const segments = [];
  for (let i = 1; i < points.length; i += 1) {
    const from = points[i - 1];
    const to = points[i];
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const length = Math.sqrt(dx * dx + dy * dy);
    const angle = Math.atan2(dy, dx) * 180 / Math.PI;
    segments.push({ style: `left:${from.x}%;top:${from.y}%;width:${length}%;transform:rotate(${angle}deg)` });
  }
  return { points, segments };
}

function normalizeChart(spec, language) {
  if (language === "echarts") spec = normalizeRawEcharts(spec);
  if (!spec || typeof spec !== "object") return null;
  const allowed = ["line", "bar", "hbar", "pie", "gauge", "scatter"];
  let type = allowed.indexOf(spec.type) >= 0 ? spec.type : "bar";
  const labels = Array.isArray(spec.labels) ? spec.labels.map(String) : [];
  let series = Array.isArray(spec.series) ? spec.series.slice(0, 2) : [];
  if (type === "gauge") series = [{ name: spec.title || "完成度", values: [number(spec.value)] }];
  if (!series.length && Array.isArray(spec.values)) series = [{ name: "数据", values: spec.values }];
  if (!series.length) return null;

  // 针对移动端优化：如果标签文字较长或超过 5 项，自动以横向条形图 (hbar) 渲染，确保商品全名 100% 完整清晰显示
  const hasLongLabels = labels.some((l) => String(l || "").length > 4);
  if (type === "bar" && (hasLongLabels || labels.length >= 6)) {
    type = "hbar";
  }

  const values = series.reduce((all, item) => all.concat((item.values || item.data || []).map(number)), []);
  const max = Math.max.apply(null, values.concat([1]));
  const items = labels.map((label, index) => {
    const value = number((series[0].values || series[0].data || [])[index]);
    const ratio = Math.max(4, Math.round((Math.abs(value) / max) * 100));
    return {
      label,
      value,
      valueText: formatNumber(value) + (spec.unit ? " " + spec.unit : ""),
      widthStyle: `width:${ratio}%`,
      heightStyle: `height:${ratio}%`,
      color: COLORS[index % COLORS.length],
    };
  });
  const result = {
    type,
    isBar: type === "bar",
    isHbar: type === "hbar",
    isLine: type === "line",
    isPie: type === "pie",
    isGauge: type === "gauge",
    isScatter: type === "scatter",
    title: String(spec.title || "经营数据图表"),
    unit: String(spec.unit || ""),
    labels,
    series,
    items,
  };
  if (result.isLine) Object.assign(result, lineGeometry(series[0].values || []));
  if (result.isPie) {
    const total = values.reduce((sum, value) => sum + Math.max(0, value), 0) || 1;
    let cursor = 0;
    const stops = items.map((item, index) => {
      const start = cursor;
      cursor += Math.max(0, item.value) / total * 100;
      item.shareText = `${Math.round((Math.max(0, item.value) / total) * 100)}%`;
      return `${COLORS[index % COLORS.length]} ${start.toFixed(1)}% ${cursor.toFixed(1)}%`;
    });
    result.pieStyle = `background:conic-gradient(${stops.join(",")})`;
    result.totalText = formatNumber(total);
  }
  if (result.isGauge) {
    const value = number(spec.value);
    const gaugeMax = Math.max(1, number(spec.max) || 100);
    const progress = Math.max(0, Math.min(100, value / gaugeMax * 100));
    result.valueText = formatNumber(value);
    result.gaugeStyle = `background:conic-gradient(#8b5d20 0% ${progress}%,#ece4d8 ${progress}% 100%)`;
  }
  if (result.isScatter) {
    const xs = labels.map(number);
    const ys = (series[0].values || []).map(number);
    const maxX = Math.max.apply(null, xs.concat([1]));
    const maxY = Math.max.apply(null, ys.concat([1]));
    result.points = ys.map((value, index) => ({
      label: labels[index] || String(index + 1),
      valueText: formatNumber(value),
      style: `left:${5 + (number(xs[index]) / maxX) * 88}%;bottom:${6 + (value / maxY) * 82}%`,
    }));
  }
  return result;
}

function parseTable(rows) {
  const split = (line) => line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
  const divider = /^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?$/;
  const hasHeader = rows.length > 1 && divider.test(rows[1]);
  const head = hasHeader ? split(rows[0]) : [];
  const bodyRows = (hasHeader ? rows.slice(2) : rows).filter(Boolean).map(split);
  const columnCount = Math.max(head.length, bodyRows.reduce((max, row) => Math.max(max, row.length), 0));
  return {
    type: "table",
    head: head.map((text) => ({ html: inlineMarkdown(text) })),
    rows: bodyRows.map((row) => ({ cells: row.map((text) => ({ html: inlineMarkdown(text) })) })),
    minWidth: Math.max(560, columnCount * 180),
  };
}

function parseArtifact(language, body) {
  const raw = safeJson(body);
  if (language === "chart" || language === "echarts") {
    const chart = normalizeChart(raw, language);
    return chart ? { type: "chart", chart } : { type: "code", language, code: body };
  }
  if ((language === "metrics" || language === "kpi") && Array.isArray(raw)) {
    return { type: "metrics", items: raw.slice(0, 6).map((item) => ({
      label: String(item.label || "指标"), value: String(item.value == null ? "" : item.value),
      change: String(item.change || ""), note: String(item.note || ""), trend: item.trend === "down" ? "down" : "up",
    })) };
  }
  if ((language === "checklist" || language === "action") && Array.isArray(raw)) {
    return { type: "checklist", items: raw.slice(0, 12).map((item) => ({
      task: String(item.task || item.text || "行动项"), impact: String(item.impact || ""),
      priorityText: item.priority === "high" ? "优先" : (item.priority === "medium" ? "本周" : "待办"),
      priority: item.priority === "high" ? "high" : "normal",
    })) };
  }
  if ((language === "compare" || language === "diff") && raw && raw.left && raw.right) {
    return { type: "compare", title: String(raw.title || "方案对比"), left: raw.left, right: raw.right };
  }
  if ((language === "callout" || language === "alert") && raw) {
    return { type: "callout", tone: raw.type === "warning" ? "warning" : "note", title: String(raw.title || "提示"), html: inlineMarkdown(raw.content || raw.text || "") };
  }
  return { type: "code", language, code: body };
}

function parseMessage(content) {
  const lines = String(content || "").replace(/\r\n?/g, "\n").split("\n");
  const blocks = [];
  let paragraph = [];
  let list = null;
  let table = [];
  let fence = null;

  const flushParagraph = () => {
    if (!paragraph.length) return;
    blocks.push({ type: "paragraph", html: inlineMarkdown(paragraph.join("\n")).replace(/\n/g, "<br>") });
    paragraph = [];
  };
  const flushList = () => {
    if (!list) return;
    blocks.push(list);
    list = null;
  };
  const flushTable = () => {
    if (!table.length) return;
    if (table.length >= 2) blocks.push(parseTable(table));
    else paragraph.push(table[0]);
    table = [];
  };

  lines.forEach((line) => {
    const trimmed = line.trim();
    const fenceMatch = trimmed.match(/^```\s*([^\s]*)/);
    if (fenceMatch) {
      if (fence) {
        blocks.push(parseArtifact(fence.language, fence.lines.join("\n")));
        fence = null;
      } else {
        flushParagraph(); flushList(); flushTable();
        fence = { language: String(fenceMatch[1] || "code").toLowerCase(), lines: [] };
      }
      return;
    }
    if (fence) { fence.lines.push(line); return; }

    const alert = trimmed.match(/^>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*)$/i);
    if (alert) {
      flushParagraph(); flushList(); flushTable();
      blocks.push({ type: "callout", tone: /warning|caution/i.test(alert[1]) ? "warning" : "note", title: /warning|caution/i.test(alert[1]) ? "需要留意" : "经营建议", html: inlineMarkdown(alert[2] || "") });
      return;
    }
    if (blocks.length && blocks[blocks.length - 1].type === "callout" && /^>\s?/.test(trimmed)) {
      const block = blocks[blocks.length - 1];
      block.html += `${block.html ? "<br>" : ""}${inlineMarkdown(trimmed.replace(/^>\s?/, ""))}`;
      return;
    }

    if (/^\|.*\|?$/.test(trimmed) && trimmed.indexOf("|", 1) >= 0) {
      flushParagraph(); flushList();
      table.push(trimmed);
      return;
    }
    flushTable();

    const heading = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      flushParagraph(); flushList();
      blocks.push({ type: "heading", level: heading[1].length, html: inlineMarkdown(heading[2]) });
      return;
    }
    const task = trimmed.match(/^[-*]\s+\[([ xX])\]\s+(.+)$/);
    const bullet = trimmed.match(/^[-*]\s+(.+)$/);
    const ordered = trimmed.match(/^\d+[.)]\s+(.+)$/);
    if (task || bullet || ordered) {
      flushParagraph();
      const kind = task ? "task" : (ordered ? "ordered" : "bullet");
      if (!list || list.kind !== kind) { flushList(); list = { type: "list", kind, items: [] }; }
      list.items.push({ html: inlineMarkdown((task && task[2]) || (bullet && bullet[1]) || ordered[1]), checked: Boolean(task && task[1].toLowerCase() === "x") });
      return;
    }
    if (!trimmed) { flushParagraph(); flushList(); return; }
    paragraph.push(line);
  });
  if (fence) blocks.push(parseArtifact(fence.language, fence.lines.join("\n")));
  flushParagraph(); flushList(); flushTable();
  return blocks.length ? blocks : [{ type: "paragraph", html: "" }];
}

module.exports = { escapeHtml, inlineMarkdown, normalizeChart, parseMessage, safeJson };
