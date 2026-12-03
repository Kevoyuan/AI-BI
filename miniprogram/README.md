# 小程序客户端切片（架构参考，非完整前端）

本目录是从私有系统的微信小程序中**抽取的客户端契约层**，不是可运行的小程序。目的是让仓库里的服务端设计——`cloudrun_server.py`、`modules/ai_jobs.py`、`/api/ai/chat-json`、`/api/ai/result`、`dashboard_cache` 的 `allow_stale` 分支——有一个可读的调用方。

## 包含什么

| 文件 | 行数 | 作用 |
|---|---:|---|
| `utils/api.js` | 205 | 请求封装、`X-DASHBOARD-TOKEN` 透传、202 轮询 |
| `utils/store.js` | 96 | 会话与看板状态的本地持久化 |
| `utils/ai_artifacts.js` | 307 | AI 输出的 Markdown / 图表 / 指标卡 / 表格渲染 |
| `utils/charts.js` | 301 | 条形榜、柱状、环形、热力、散点等图表数据整形 |
| `utils/echarts_theme.js` | 211 | ECharts 主题与 Option 生成 |
| `utils/format.js` | 103 | 金额、百分比、日期、相对宽度等展示格式化 |
| `pages/ai/ai.js` | 432 | AI 会话页逻辑：异步任务提交、轮询、用量账本 |
| `config.js` | 4 | 环境配置（占位值，需替换） |

## 不包含什么，以及为什么

| 未包含 | 规模 | 原因 |
|---|---:|---|
| 10 个 `.wxml` 布局 | 1667 行 | 纯像素级 UI，不传达任何架构决策 |
| 11 个 `.wxss` 样式 | 1815 行 | 同上 |
| `components/ec-canvas/` | 376 行 | 第三方 vendored 的 ECharts 适配层，不适合放进开源仓库 |
| 其余 7 个页面的 JS | ~1600 行 | 与本仓库的服务端设计无对应关系 |

小程序的 WXML 与 WXSS 合计占全部代码的 **43%**。把它们搬进来只会增加仓库体积，不会让任何架构问题变得更清楚。

更关键的是**可验证性**：完整小程序需要微信开发者工具、你自己的 AppID 和已配置的云托管环境才能编译运行；而 `config.js` 里的凭据必须是占位值。结果是克隆仓库的人拿到 8000 行**跑不起来、也无法测试**的代码。对一个以可复现为卖点的仓库来说，这是负资产。

而下面这 1000 多行是纯 JavaScript，**可以真的跑测试**：

```
$ node --test tests/miniprogram_utils.test.js tests/ai_miniprogram_artifacts.test.js
# tests 21  +  # tests 1
# fail 0
```

## 微信运行时依赖

只有两个文件会调用 `wx.*`，其余模块刻意保持纯函数：

| 文件 | 依赖 |
|---|---|
| `utils/api.js` | `wx.cloud.callContainer`、`wx.getStorageSync`、`wx.setStorageSync` |
| `pages/ai/ai.js` | `Page()`、`wx.setStorageSync`、`wx.navigateTo` 等页面生命周期 |

`utils/ai_artifacts.js`、`charts.js`、`echarts_theme.js`、`format.js` 零微信依赖，因此可以在 Node 中直接单元测试。`utils/store.js` 通过 `api.js` 间接依赖 `wx`。

## 这套客户端为什么长成这样

三个约束决定了它的形状，它们也是本仓库服务端那部分设计的由来：

**1. 微信网关约 15 秒硬超时（错误码 102002）。**
银豹一次完整取数要登录并串行导出 11 张报表，远超预算。因此客户端从不长时间挂住请求，服务端则做了三件事配合：`/api/dashboard` 永远快速返回（`ready` / `stale` / `202 building`）；`fetch_live_pospal_data(allow_stale=True)` 立即返回过期缓存并由后台线程刷新；启动时预热当月、今日、本周三个查询。

**2. 流式响应在微信里用不了。**
浏览器走 SSE（`/api/ai/chat`），小程序走提交 + 轮询（`/api/ai/chat-json` → `202 {jobId}` → `/api/ai/result?jobId=`）。`modules/ai_jobs.py` 就是为了给这条链路做任务快照与过期清理。

**3. 身份由网关注入，不由客户端声明。**
云托管在请求里注入 `X-WX-OPENID` / `X-WX-FROM-APPID`。`cloudrun_server.py` 据此做 OpenID 白名单与共享密码解锁，客户端只负责把 `/api/unlock` 换来的 token 放进 `X-DASHBOARD-TOKEN`。

## 如果要在自己的小程序里使用

1. 把 `config.js` 的 `appId` / `envId` / `service` 换成你自己的值。
2. 部署 `cloudrun_server.py` 到微信云托管（`Dockerfile` 与 `wxcloud.config.json` 已就绪），并配置 `WX_APPID`、`WX_ADMIN_OPENIDS`、`DASHBOARD_AUTH_PASSWORD`。
3. 页面与样式需要自己实现——本目录只提供数据层与渲染逻辑。

## 与服务端的关系

```text
pages/ai/ai.js          会话与轮询
  └── utils/api.js      202 → 轮询 → result
        └── utils/store.js
              └── (HTTP) cloudrun_server.py
                    ├── /api/ai/chat-json   → modules/ai_jobs.create_job()
                    ├── /api/ai/result      → modules/ai_jobs.snapshot()
                    └── /api/dashboard      → modules/dashboard_cache.get()
```

`tests/ai_miniprogram_artifacts.test.js` 与 `tests/miniprogram_utils.test.js` 覆盖的是这条链路里**不依赖微信运行时**的那部分。
