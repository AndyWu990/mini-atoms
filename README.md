# Mini Atoms

[![CI](https://github.com/AndyWu990/mini-atoms/actions/workflows/ci.yml/badge.svg)](https://github.com/AndyWu990/mini-atoms/actions/workflows/ci.yml)

用一句话描述需求，AI 智能体生成多文件 React 应用，并在网页里**实时预览、继续对话修改、版本回滚、一键发布和下载**。

- 在线地址：https://mini-atoms-production.up.railway.app （Railway 试用额度部署，数据库在 Neon；试用期内常驻在线，试用结束后需切到 Free 计划并重新部署，Free 计划下闲置 5–10 分钟会休眠、首次访问需等待唤醒，见「部署」）
- 流程：`Planner（需求说明 JSON）→ Engineer（工具调用写文件）→ Checker（静态校验，失败回传重试一次）→ 保存版本`
- 栈：Vite + React + TS + Tailwind + Sandpack ｜ FastAPI + SQLAlchemy(async) + Postgres ｜ OpenAI 兼容接口（线上用 DeepSeek，也可换 OpenRouter / 千问 / 智谱）｜ 单容器部署

## 截图

**线上真实生成**：左侧是 Planner 之后的步骤时间线（写入的文件、Checker 抓到漏写入口并自动重试、保存版本），右侧是 Sandpack 里实时运行的应用。

![生成与预览](docs/screenshots/generate-and-preview.png)

**需求规划卡片与文件写入时间线**（早期用真实免费模型生成的番茄钟）：

![规划与时间线](docs/screenshots/planner-and-timeline.png)

**自动修复**：预览报运行时错误后，只上报一次，后端启动 fix run，保存 v2，预览自动更新（此图用脚本化 LLM 故意制造崩溃来验证闭环）：

![自动修复](docs/screenshots/auto-fix.png)

## 评审体验提示

- **建议路径**：首页点一个示例需求 → 看左侧时间线实时推进 → 在预览里操作生成的应用 → 在输入框提出修改（例如"加个深色模式"）→ 切到「版本」页回滚 → 点「发布」拿到公开链接 → 点「下载」。
- **生成耗时**：线上用 DeepSeek（`deepseek-flash`），一次生成约 30–75 秒（本地实测 20–33 秒，线上更慢，原因未确认，可能是机房到模型服务的网络）；过程中刷新页面不会丢失进度，时间线会从事件日志回放。
- **额度有限**：每人每小时最多 5 次生成，全站每日有费用预算上限（默认 1 美元，约 50 次生成）；超限时页面会直接提示。一次生成实测约 2–4.5 万输入、1 万左右输出 token，按 DeepSeek 标价约 0.02 美元。
- **首次打开可能稍慢**：服务在试用期内常驻在线；试用结束后若转为 Free 计划，闲置休眠后的第一个请求需要等待唤醒（偶尔返回 502，刷新即可）。预览优先用 Sandpack（依赖 codesandbox.io），加载慢或被拦截时会自动切到服务端构建的备用预览（见取舍 8）。

## 架构

```
浏览器                                     FastAPI（一个进程）                    外部
┌──────────────────────┐   POST /projects   ┌───────────────────────────┐
│ 首页 / 工作区 / 公开页 │ ───────────────▶ │ API ─▶ RunExecutor          │      ┌────────────┐
│                      │                  │        │ asyncio 任务+信号量  │ ───▶ │ LLMProvider │ DeepSeek 等
│  时间线 ◀── SSE ──────┼── events?after ──│ SSE ◀─ run_events（DB）      │      └────────────┘
│  Sandpack 预览        │                  │        ▲ 写事件 → 唤醒 SSE   │
│   └ 编译/运行报错 ────┼─ runtime-errors ▶│ 自动修复 run（同一版本链≤2次）│      ┌────────────┐
└──────────────────────┘                  └────────────┬──────────────┘ ───▶ │ Postgres    │
                                                       └───────────────       └────────────┘
```

**目录**

```
backend/app/
  main.py        应用工厂、生命周期（建表、清理孤儿 run）、托管前端构建产物
  config.py      环境变量（含 Neon 等托管 Postgres 连接串的兼容转换）
  models.py      projects / messages / runs / run_events / versions
  owner.py       匿名 owner_id：服务端写入的 HttpOnly cookie（纯 ASGI 中间件）
  events.py      run_events 写入 + EventBus 唤醒 + SSE 格式化
  api/           projects.py  runs.py（SSE、runtime-errors）  public.py（/api/p/:slug）
  agent/         planner  engineer  checker  save  pipeline  prompts  workspace
  llm/           base.py（LLMProvider 接口）  openai_provider.py  demo.py（离线）
  services/      preview.py（服务端 esbuild 备用预览）  execution.py（RunExecutor）  limits.py（限流与预算）  export.py（zip）
  tests/         50 多个 pytest（假 LLM 覆盖全流程，不依赖网络和数据库服务）
frontend/src/    pages/（Home Workspace PublicPage）  components/  lib/（api events timeline sandbox）
```

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/projects` `{prompt}` | 创建项目并启动 create run，返回 `{project, run}` |
| GET | `/api/projects` · `/api/projects/:id` | 列表 / 详情（消息、版本、runs、当前版本文件、活动 run） |
| POST | `/api/projects/:id/messages` `{content}` | 提出修改，启动 iterate run（202） |
| GET | `/api/runs/:id/events?after=seq` | **SSE**：先回放已存事件，再推送新事件，终止事件后关流 |
| POST | `/api/runs/:id/runtime-errors` `{errors}` | 预览报错 → 触发 fix run；同一版本链最多自动修 2 次 |
| GET · POST | `/api/projects/:id/versions/:vid` · `…/restore` | 查看 / 回滚（回滚生成**新版本**，不删历史） |
| POST · DELETE | `/api/projects/:id/publish` | 发布 / 取消发布 → 公开只读页 `/p/:slug`（读 `GET /api/p/:slug`） |
| GET | `/api/projects/:id/export` | 下载可运行的 Vite 项目 zip |

## 关键设计与取舍

**1. 事件日志即真相（刷新不丢进度）。** 所有进度先写入 `run_events(run_id, seq, type, payload)`，SSE 只是读这张表：先按 `seq > after` 回放，再等待新事件。进程内的 `EventBus` 只是"唤醒提示"，丢了也不影响正确性（15 秒心跳 + 重新读表），所以以后拆成 API + worker 也不用改 SSE。重连用 `?after=` 或 `Last-Event-ID`，不会丢也不会重复。

**2. 终止事件与终态状态在同一个事务提交。** 测试中发现过一个竞态：先提交 `status=failed` 再单独写 `run.failed` 事件时，SSE 恰好读在两者之间会提前关流，客户端永远收不到终止事件。修复：二者原子提交，SSE 先读状态再读事件。

**3. 一个项目同一时间只有一个 run，由数据库保证。** `runs(project_id)` 上的部分唯一索引（`status IN ('queued','running')`），而不是靠应用层加锁。服务重启时，遗留的 queued/running run 会被标记失败并写入终止事件，避免前端一直等。

**4. Agent 是"步骤列表"。** `pipeline_for(kind)` 返回 `Step` 列表（create: Planner→Engineer+Checker→Save；iterate/fix 去掉 Planner）。Engineer 只能通过 `write_file / delete_file / finish` 三个工具行动；写入时就拒绝保留路径（`/index.tsx`、`/package.json` 等由沙箱提供）、`..` 路径、超大文件。流式输出里一读到 `path` 就推送"正在写入 xxx"，所以时间线是实时的。Checker 是纯函数：入口是否存在、import 是否在依赖白名单内、**相对 import 的目标文件是否存在**、文件数/大小；不通过则把问题回传 Engineer 重试一次，仍失败则 run 失败、不保存坏版本。真实模型测试里 Checker 抓到过"漏写入口 `/App.tsx`"并被重试修好。

**5. 自动修复有硬上限，且按"版本链"计数。** 预览把报错发给 `runtime-errors`，后端只在"该版本仍是当前版本、没有活动 run、该版本链已用修复次数 < 2"时才启动 fix run。每个版本记录 `fix_attempts`，fix 产生的新版本继承 `+1`，所以不会出现"修一次产生新版本、又各修两次"的无限链。前端每个版本最多上报一次。

**6. 发布的是快照；回滚是新增版本。** 发布固定在当时的版本（`published_version_id`），之后继续迭代不影响公开页，再发布才更新，链接不变。回滚把旧文件复制成最新版本，历史线性、永不丢失。

**7. 限流与成本保护全部基于 `runs` 表。** 三层（便宜到贵）：全局每日 run 数 → 全局每日预算（token × 单价估算）→ 每个匿名 ID 每小时次数（同 IP 为 3 倍，自动修复不计入个人额度但计入全局）。超限返回 `429 + Retry-After`，页面直接显示中文提示。IP 取 `X-Forwarded-For` **从右数**第 `TRUSTED_PROXY_HOPS` 个，因为最左边的值可被客户端伪造（有测试）。另有单次 run 超时 180 秒、`max_tokens`、并发信号量、Key 只在服务端。

**8. 预览首选浏览器里的 Sandpack，失败时自动切到服务端构建的备用预览。** Sandpack 的好处是零服务端成本、天然隔离，代价是它要从 `codesandbox.io` 下载打包器和依赖，被广告拦截 / 代理 / 网络挡住时预览完全不可用（上线后我在自己的浏览器里就遇到了，评审也可能遇到）。所以加了备用路径：加载超过 10 秒给出"使用备用预览"按钮，25 秒仍未加载或 Sandpack 超时则自动切换。备用预览由服务端用 esbuild（静态原生二进制，运行时不需要 Node）把同一份代码构建成**一个自包含的 HTML**，React / recharts / lucide-react / date-fns 来自镜像里固定版本的 node_modules，Tailwind 的 Play 脚本也放在仓库里由自己托管，**全程不访问任何外部域名**。安全上，这段 HTML 里是 LLM 写的代码，所以响应头带 `Content-Security-Policy: sandbox`（不含 `allow-same-origin`），前端 iframe 同样不授予同源，生成的代码拿不到访客的 cookie、调不了我们的 API；构建子进程只拿到最小环境变量，不会看到 `LLM_API_KEY` 等密钥；预览只对所有者或已发布的版本开放。代价：沙箱里没有真正的 `localStorage`，用内存实现代替，**备用预览刷新后数据不保留**（界面上有标注）；镜像多出约 100 MB；esbuild 只打包不做类型检查。

**9. 建表用 `create_all`，没有迁移工具。** 在这个范围内足够，且每次启动幂等；代价是改表需要手工处理。这是我认为后续最该补的工程项之一（见优先级）。

**10. 对不稳定的免费模型要有韧性，而不是只写进"已知限制"。** 上线后的真实数据（失败的 run 里全是上游限流或超时）促成了这几项：瞬时错误（限流 / 超时 / 5xx）在提供方层按 3 / 8 / 15 秒退避重试，且只在尚未流出任何内容时重试，避免重复写文件；**Planner 是可选的**，它遇到瞬时错误或超过 45 秒就降级为直接使用原始需求，不让整个 run 失败；`finish()` 在入口 `/App.tsx` 缺失时被拒绝并留在同一轮对话里补写；**真正导致"漏写入口"的根因是轮数上限**：免费模型每一轮只写一个文件，旧的 6 轮上限会在它写到入口之前截断（日志里每次都正好写了 6 个文件），所以把上限提到 12，并让提示词要求"3–6 个文件、入口先写"，实测同一需求从"11 次调用超时失败"变成"6 次调用成功、无 Checker 重试"；失败的 run 可以在**同一个项目**里一键重试，重试不计入个人每小时额度（失败多半不是用户的错）但仍计入全局每日上限，自动修复失败则不提供重试，以免绕过"每个版本最多自动修 2 次"。免费模型账号级每天约 50 次请求这个**硬上限无法靠代码消除**，要稳定只能换付费模型或自备额度。

## 扩展点

| 扩展点 | 现状 | 如何替换 |
|---|---|---|
| **LLMProvider** | `llm/base.py` 的 `Protocol`：`chat(model, messages, tools, max_tokens, on_event)`，流式事件为 `ToolCallDelta/Done`。实现：OpenAI 兼容（DeepSeek / OpenRouter / 千问等）、离线 demo | 新增实现并在 `main.build_llm` 选择；支持备选模型链（`LLM_MODEL_FALLBACKS`） |
| **可插拔 Agent 步骤** | `agent/types.py` 的 `Step` 协议，`pipeline.py` 的 `pipeline_for` 返回步骤列表 | 新增 `Step.run(ctx)`（如 Reviewer、截图视觉检查）放进列表即可，步骤共享 `RunContext` |
| **PreviewRuntime** | `frontend/src/components/WorkPreview.tsx` 导出的 `PreviewRuntimeProps` 契约；页面只依赖它，Sandpack 是其中一个实现 | 用同一契约实现"远程沙箱 iframe"（容器/E2B 提供 URL），并把 `onRuntimeErrors` 接到其错误回传 |
| **任务执行** | `services/execution.py` 的 `RunExecutor` 协议（`submit/shutdown`），`InProcessExecutor` 用 asyncio 任务 + 信号量 | 换成"入队 run_id，worker 调用 `execute_run`"：run、事件、版本全在 DB，SSE 不需要改 |

## 完成度

**已完成并验证**
- 主流程：首页（示例需求、最近项目）→ 工作区（对话 + 步骤时间线 + 预览/代码/版本）→ 迭代修改；刷新后时间线从事件回放重建。
- 自动修复闭环：用"故意运行时崩溃"的脚本化 LLM 在真实浏览器里验证：Sandpack 报错 → 只上报一次 → fix run → 新版本 → 预览自动更新。
- 版本查看与回滚；发布（快照）与取消发布；下载 zip（解压后 `npm install && npm run build` 实测通过）。
- 限流 / 预算 / 超时 / 并发控制（单元测试覆盖，含 IP 伪造）。
- 真实模型：线上用 DeepSeek `deepseek-flash`。本地用真实浏览器连续跑了 2048 / 番茄钟 / 记账本 / 习惯打卡 / 看板各 2 轮，全部一次成功、无重试、无 429、预览无运行时报错（耗时 20–33 秒）；线上冒烟 2 次成功（54–73 秒）。此前用 OpenRouter 免费模型也跑通过，但慢且常被限流。样本很小，不代表稳定性统计。
- 后端 40 多个测试；GitHub Actions 在干净网络里构建部署镜像并对着真实 Postgres 冒烟，已通过。

**已知限制（诚实说明）**
- **依赖第三方模型服务**：现在用的是付费的 DeepSeek，实测稳定得多，但它出故障、余额耗尽或触发每日预算时，生成会失败（页面会有提示，可一键重试）。预算和余额需要人工关注。
- **按量计费，没有账户体系**：限额按匿名 ID / IP 估算，防不住有意滥用，全局每日预算是最后一道保险。
- **预览依赖外部 CDN**（见取舍 8）。
- **单进程假设**：EventBus、信号量、孤儿 run 清理都假设单实例；多实例需先换执行器（见扩展点）。
- **限额是近似的**：token 在 run 结束才记录，并发请求可能略微超出；要精确需 Redis 计数。
- 没有取消正在运行的 run、没有删除项目、没有流式展示模型的"思考/文字"、移动端只做了基础适配。
- **换成免费模型会明显变差**：之前用 OpenRouter `:free` 模型时实测约 45 token/秒、一次生成 1.5–3 分钟，非常接近 180 秒超时，上游共享池常被限流，账号级每天约 50 次请求。代码里保留了对它的韧性处理（退避重试、Planner 降级、备选模型链），但不建议用它做线上演示。
- 浏览器端到端检查是我手工用 Playwright 脚本跑的，**没有放进仓库的自动化测试**；仓库里自动化的是后端测试 + CI 镜像冒烟。

## 后续扩展与优先级

| 优先级 | 事项 | 原因 |
|---|---|---|
| P0 | 引入 Alembic 迁移 | 现在改表要手工，是上线后最大的运维风险 |
| P0 | 把浏览器端到端检查固化为 CI 中的 Playwright 用例 | 目前最关键的"预览能跑 + 自动修复"只靠手工验证 |
| P1 | 取消运行中的 run；删除项目 | 用户可控性（失败重试已完成） |
| P1 | 任务执行换成队列 + worker；Redis 计数限流 | 支持多实例与精确限额 |
| P1 | 生成质量：把 Checker 扩展为真实的 `tsc` 类型检查 / 构建检查，失败回传 Engineer | 比静态 import 检查更早抓到错误，减少"先崩再修"的体验 |
| P2 | `PreviewRuntime` 的远程沙箱实现 | 摆脱 CDN 依赖，可支持后端代码 / 更多依赖 |
| P2 | 流式展示模型输出、对话式澄清需求、模板库 | 体验提升 |
| P3 | 账号体系与跨设备项目同步 | 目前按匿名 cookie 归属，换浏览器看不到旧项目 |

## 本地运行

```bash
docker compose up -d db                      # 本地 Postgres（或在 .env 里改用 SQLite，见下）
cp .env.example .env                         # 填 LLM_API_KEY；无 key 可设 LLM_PROVIDER=demo
cd backend && uv sync && uv run uvicorn app.main:app --reload
cd frontend && npm install && npm run dev    # http://localhost:5173，/api 代理到 :8000
scripts/smoke.sh                             # 用 curl 跑通 create + SSE + 回放
cd backend && uv run pytest                  # 测试用 SQLite，不读取 .env，无需任何外部服务
```

不想装 Postgres：`.env` 里写 `DATABASE_URL=sqlite+aiosqlite:///./dev.db`（仅本地开发/测试；生产镜像不含 SQLite 驱动）。

## 限流与预算配置

`DAILY_RUN_LIMIT`（全局每日 run 数，`0` 表示不限制；用免费模型时用它保护共享额度，线上用 DeepSeek 时靠预算控制）· `DAILY_BUDGET_USD` + `LLM_PRICE_IN_PER_M/OUT_PER_M`（全局每日预算；免费模型把单价设为 0）· `RATE_LIMIT_PER_HOUR`（每匿名 ID 每小时次数）· `TRUSTED_PROXY_HOPS`。完整变量与"零成本预设"见 `.env.example`。

## 换成国内模型（不用境外支付）

后端走 OpenAI 兼容接口，换厂商只需要改环境变量（预设见 `.env.example` 末尾）。要点：

- **思考模式要关掉**：DeepSeek / 智谱 GLM 默认开启思考模式，而"带工具的多轮对话必须回传 `reasoning_content`，否则 400"（DeepSeek 官方文档原文），我们的 Engineer 是多轮工具调用，所以用 `LLM_EXTRA_BODY={"thinking": {"type": "disabled"}}` 关闭；关掉也更快、更省。
- **OpenRouter 专属功能自动只在 OpenRouter 上启用**：备选模型链（`LLM_MODEL_FALLBACKS`）和 `parallel_tool_calls` 不会发给其他厂商，国内厂商请把 `LLM_MODEL_FALLBACKS` 留空。
- **并行工具调用**：`LLM_PARALLEL_TOOL_CALLS=true` 让模型一次响应里写多个文件（默认只对 OpenRouter 开启）；免费模型每轮只写一个文件是它超时的主因。线上的 DeepSeek **没有打开**这个参数也只需 30–75 秒，我没有测试过打开后的效果。
- **价格按美元配置**：`LLM_PRICE_IN_PER_M / OUT_PER_M` 用来估算每日预算，按厂商标价的美元值填（人民币价格先换算）。
- 单元测试覆盖了请求字段的构造；**不同厂商的真实行为请以首次冒烟为准**（`scripts/smoke.sh`）。

## 备用预览：本地启用与验证

```bash
cd backend/preview && npm ci     # 安装 esbuild 和固定版本的依赖（版本须与 frontend/src/lib/sandbox.ts 一致）
cd .. && uv run pytest           # 没装时相关测试会自动跳过
```

端到端验证（真实 Chrome）：同时拦截 `codesandbox.io` 和 `cdn.tailwindcss.com` 后，加载慢时出现切换按钮、约 25 秒自动切换；沙箱 iframe 内应用正常渲染且 Tailwind 样式生效；应用在备用预览里崩溃 → 报错经 `postMessage` 回传 → 只上报一次 → 自动修复 → 预览变成修复后的版本。正常网络下不会误触发。CI 还会在镜像里构建并请求这个预览。

## CI 与锁文件

`.github/workflows/ci.yml` 每次推送运行：后端 ruff + pytest、前端类型检查 + 构建、以及**构建部署用的镜像并对着真实 Postgres 冒烟**（健康检查、前端托管、SPA 回退、完整的 create + SSE 流程）。

`backend/uv.lock` 与 `frontend/package-lock.json` 必须指向公共源：`pyproject.toml` 与 `frontend/.npmrc` 已显式声明，防止开发者本机的私有镜像地址被写进锁文件（那样公网构建会 401，还会泄漏内部域名）。

## 部署

镜像与平台无关（读取 `$PORT`，健康检查 `/api/health`），只需设置环境变量，见 `.env.example`。**当前线上实例**：Railway（新账号试用额度，无需信用卡；仓库根目录的 `railway.json` 指定用 Dockerfile 构建）+ Neon 免费 Postgres + DeepSeek（`deepseek-flash`，关闭思考模式；线上变量：`DAILY_BUDGET_USD=1`、`DAILY_RUN_LIMIT=0`、`RATE_LIMIT_PER_HOUR=5`）。

部署步骤（Railway）：New Project → Deploy from GitHub repo（授权时只勾选本仓库）→ 在 Variables 的 RAW Editor 里粘贴 `.env.example` 所列变量（`DATABASE_URL` 用 Neon 的**直连**串，即主机名不含 `-pooler`）→ Settings → Networking → Generate Domain。

其他平台的说明：
- **Render 免费 Web 服务**现在创建服务时要求绑定信用卡（仅 $1 临时授权），所以没有采用。
- **休眠与到期**（Railway 官方文档）：试用期内（30 天或 $5 额度先用完为止）服务不休眠；试用结束后服务停止，切换到 Free 计划（无需信用卡，每月 $5 用量）并重新部署即可恢复，此后服务闲置 5–10 分钟（以无出站流量计）会休眠，下一次请求唤醒，**首次请求可能慢，偶尔返回 502，刷新即可**。生成进行中有持续的出站流量，不会被休眠打断。
- 如果换回 OpenRouter 免费模型：账号级约 50 次请求/天，一次生成消耗 2–8 次，需要用 `DAILY_RUN_LIMIT` 做全局保护。
- Neon 的 `sslmode=require&channel_binding=require` 连接串会被自动转换为 asyncpg 兼容形式；请用直连地址，池化地址（PgBouncer）与 asyncpg 的预编译语句组合我没有验证过。
- **部署后必查：限流用的客户端 IP 是否正确。** 跑一次生成后，在 Neon 的 SQL 编辑器执行 `select client_ip from runs order by created_at desc limit 3;`，应该是你自己的公网 IP。如果是平台代理的 IP（所有人共用一个地址，会被同 IP 限额集体限流），把 `TRUSTED_PROXY_HOPS` 调大。
