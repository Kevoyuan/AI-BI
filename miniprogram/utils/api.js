const config = require("../config");

// WeChat's callContainer gateway aborts a request after roughly 15s. The
// server now answers /api/dashboard instantly (cached / stale / 202) and does
// the expensive PosPal download in the background, so the client polls instead
// of holding a request open.
const DASHBOARD_TIMEOUT_MS = 20000;
const DASHBOARD_MAX_WAIT_MS = 0; // 0 表示不限制最大等待时长，取消加载时间过长停止服务
const AI_MAX_WAIT_MS = 0; // 0 表示取消 AI 等待时长超时中断，持续等待任务返回

function normalizeData(data) {
  if (typeof data !== "string") return data;
  try { return JSON.parse(data); } catch (_) { return { error: data }; }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function request(path, options = {}) {
  return new Promise((resolve, reject) => {
    wx.cloud.callContainer({
      config: { env: config.envId },
      path,
      method: options.method || "GET",
      data: options.data,
      timeout: options.timeout || 15000,
      header: {
        "X-WX-SERVICE": config.service,
        "content-type": "application/json",
        "X-DASHBOARD-TOKEN": wx.getStorageSync("dashboardAccessToken") || "",
      },
      success(res) {
        const data = normalizeData(res.data);
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve({ statusCode: res.statusCode, data });
          return;
        }
        const error = new Error((data && data.error) || `服务返回 ${res.statusCode}`);
        error.statusCode = res.statusCode;
        error.data = data;
        reject(error);
      },
      fail(err) {
        reject(new Error(err.errMsg || "无法连接微信云托管"));
      },
    });
  });
}

function callContainer(path, options = {}) {
  return request(path, options).then((res) => res.data);
}

/**
 * Fetch a dashboard payload, polling while the server warms its cache.
 *
 * Resolves as soon as usable data exists — including a `stale` payload served
 * from the previous download, which the page then upgrades in the background.
 * Rejects only after `maxWait` if the server never produces any data.
 */
async function getDashboard(preset = "month", refresh = false, opts = {}) {
  const maxWait = opts.maxWait || DASHBOARD_MAX_WAIT_MS;
  // 默认 compact=1：服务端仅裁掉体积最大的 raw 明细，其余字段都保留。
  // 只有「明细」页需要 raw，此时传 compact=false 单独拉取。
  const compact = opts.compact === false ? "0" : "1";
  let query = `compact=${compact}${refresh ? "&refresh=1" : ""}`;
  if (preset in { today: 1, yesterday: 1, before_yesterday: 1, week: 1, last_week: 1, month: 1, last_month: 1 }) {
    query += `&preset=${preset}`;
  } else if (/^\d{4}-\d{2}$/.test(preset)) {
    const [y, m] = preset.split("-");
    query += `&year=${y}&month=${parseInt(m, 10)}`;
  } else if (/^\d{4}-\d{2}-\d{2}$/.test(preset)) {
    query += `&date_from=${preset}&date_to=${preset}`;
  } else if (typeof preset === "string" && preset.includes("~")) {
    const [from, to] = preset.split("~");
    query += `&date_from=${from.trim()}&date_to=${to.trim()}`;
  } else {
    query += `&preset=${encodeURIComponent(preset)}`;
  }
  const startedAt = Date.now();

  for (;;) {
    try {
      const res = await request(`/api/dashboard?${query}`, {
        timeout: DASHBOARD_TIMEOUT_MS,
      });
      const payload = res.data;

      if (res.statusCode === 202 || !payload || payload.cacheState === "building") {
        if (maxWait > 0 && Date.now() - startedAt > maxWait) {
          throw new Error("经营数据准备超时，请稍后下拉重试");
        }
        await sleep(((payload && payload.retryAfter) || 2) * 1000);
        continue;
      }

      if (payload.error) throw new Error(payload.error);
      return payload;
    } catch (err) {
      if (err && (String(err.message).includes("超时") || String(err.message).includes("timeout") || String(err.message).includes("无法连接"))) {
        if (maxWait > 0 && Date.now() - startedAt > maxWait) {
          throw err;
        }
        await sleep(2000);
        continue;
      }
      throw err;
    }
  }
}

function whoAmI() {
  return callContainer("/api/whoami");
}

function getAICostConfig() {
  return callContainer("/api/ai/cost-config");
}

async function unlock(password) {
  const result = await callContainer("/api/unlock", {
    method: "POST",
    data: { password },
  });
  if (!result.accessToken) throw new Error("服务未返回访问凭证");
  wx.setStorageSync("dashboardAccessToken", result.accessToken);
  return result;
}

/**
 * Ask the AI advisor.
 *
 * A full answer usually takes longer than the ~15s gateway, so the server
 * accepts the job and returns 202; we then poll /api/ai/result until it is
 * done. Resolves with `{ answer, usage }`.
 */
async function askAI(body) {
  let res;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      res = await request("/api/ai/chat-json", {
        method: "POST",
        data: body,
        timeout: DASHBOARD_TIMEOUT_MS,
      });
      break;
    } catch (err) {
      if (attempt === 2) throw err;
      await sleep(1500);
    }
  }

  if (res.statusCode !== 202) return res.data;

  const jobId = res.data && res.data.jobId;
  if (!jobId) throw new Error("智能服务未返回任务号");

  const startedAt = Date.now();
  let consecutiveNetworkErrors = 0;

  for (;;) {
    if (AI_MAX_WAIT_MS > 0 && Date.now() - startedAt > AI_MAX_WAIT_MS) {
      throw new Error("智能回答超时，请重试");
    }
    await sleep(2500);

    try {
      const job = await request(`/api/ai/result?jobId=${encodeURIComponent(jobId)}`, {
        timeout: 15000,
      });
      consecutiveNetworkErrors = 0;
      const result = job.data || {};
      if (result.status === "done") {
        return { answer: result.answer || "", usage: result.usage };
      }
      if (result.status === "error") {
        const err = new Error(result.error || "智能服务暂不可用");
        err.isBusinessError = true;
        throw err;
      }
    } catch (err) {
      if (err && err.isBusinessError) {
        throw err;
      }
      const msg = String((err && err.message) || "");
      if (
        msg.includes("102002") ||
        msg.includes("超时") ||
        msg.includes("timeout") ||
        msg.includes("无法连接")
      ) {
        consecutiveNetworkErrors += 1;
        // 允许连续最多 15 次网络或网关超时抖动（约 40 秒缓冲），不轻易中断服务
        if (consecutiveNetworkErrors <= 15) {
          await sleep(1500);
          continue;
        }
      }
      throw err;
    }
  }
}

module.exports = { askAI, callContainer, getAICostConfig, getDashboard, request, sleep, unlock, whoAmI };
