/**
 * 跨页面共享的经营数据层。
 *
 * 八个页面读的都是同一份 dashboard payload，若各自请求会重复拉 139KB 并让
 * 服务端反复命中缓存。这里按 preset 做进程内缓存 + 请求去重：
 *   - 同一个 preset 的并发请求合并为一个
 *   - 时间范围（activePreset）是全局的，概览页切换后其余页面随之下次生效
 *   - raw 明细体积大（约 413KB），单独按需拉取，不进入常规缓存
 */
const api = require("./api");

const cache = {};     // preset -> payload
const inflight = {};  // preset -> Promise
let activePreset = "month";
let version = 0;
let rawCache = null;
let rawInflight = null;

function getActivePreset() {
  return activePreset;
}

/** 切换全局时间范围；变化后 version +1，页面据此判断是否需要重新渲染。 */
function setActivePreset(preset) {
  if (preset && preset !== activePreset) {
    activePreset = preset;
    version += 1;
  }
  return activePreset;
}

function getVersion() {
  return version;
}

function peek(preset = activePreset) {
  return cache[preset] || null;
}

function load(preset = activePreset, refresh = false) {
  const key = preset || activePreset;
  if (!refresh && cache[key]) return Promise.resolve(cache[key]);
  if (inflight[key]) return inflight[key];

  inflight[key] = api
    .getDashboard(key, refresh)
    .then((payload) => {
      cache[key] = payload;
      delete inflight[key];
      return payload;
    })
    .catch((error) => {
      delete inflight[key];
      throw error;
    });

  return inflight[key];
}

/** 明细页专用：单独拉取含 raw 的完整 payload。 */
function loadRaw(preset = activePreset) {
  if (rawCache && rawCache.preset === preset) return Promise.resolve(rawCache.payload);
  if (rawInflight) return rawInflight;

  rawInflight = api
    .getDashboard(preset, false, { compact: false })
    .then((payload) => {
      rawCache = { preset, payload };
      rawInflight = null;
      return payload;
    })
    .catch((error) => {
      rawInflight = null;
      throw error;
    });

  return rawInflight;
}

function clear() {
  Object.keys(cache).forEach((key) => delete cache[key]);
  Object.keys(inflight).forEach((key) => delete inflight[key]);
  rawCache = null;
  rawInflight = null;
  version += 1;
}

module.exports = {
  clear,
  getActivePreset,
  getVersion,
  load,
  loadRaw,
  peek,
  setActivePreset,
};
