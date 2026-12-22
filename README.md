# Mini Atoms

用一句话描述需求，AI 智能体生成多文件 React 应用，并在网页中实时预览（Planner → Engineer → Checker → 保存版本）。

> 完整的实现思路、取舍、完成度与后续计划将在 README 最终版补充（进度：主流程、自动修复、限流预算、发布页与 zip 导出已完成，并已用真实免费模型跑通；待做：线上部署（镜像构建将由 CI 在干净网络验证）、README 终稿）。

## 目录结构

```
backend/             FastAPI（uv 管理依赖）
  app/
    main.py          应用工厂、生命周期、托管前端构建产物
    config.py        环境变量配置
    models.py        projects / messages / runs / run_events / versions
    owner.py         匿名 owner_id cookie 中间件
    events.py        run_events 写入 + EventBus 唤醒 + SSE 格式化
    api/             projects.py（项目/消息/回滚）、runs.py（SSE、runtime-errors）
    agent/           planner / engineer / checker / save / pipeline（步骤可插拔）
    llm/             LLMProvider 接口、OpenAI 兼容实现、离线 demo 实现
    services/        execution.py（RunExecutor：asyncio 任务 + 信号量 + 超时）
  tests/             pytest（假 LLM 覆盖全流程）
frontend/            Vite + React + TS + Tailwind
scripts/smoke.sh     curl 冒烟脚本
Dockerfile           多阶段构建，FastAPI 托管前端产物
railway.json         Railway 部署配置
```

## 本地运行

```bash
docker compose up -d db                      # 本地 Postgres
cp .env.example .env                         # 填 LLM_API_KEY；无 key 可设 LLM_PROVIDER=demo
cd backend && uv sync && uv run uvicorn app.main:app --reload
cd frontend && npm install && npm run dev    # http://localhost:5173，/api 代理到 :8000
scripts/smoke.sh                             # 用 curl 跑通 create + SSE + 回放
cd backend && uv run pytest                  # 测试（SQLite，无需外部依赖）
```

## 延展能力：发布与导出

- `POST /api/projects/:id/publish` 生成稳定的公开链接 `/p/<slug>`；发布的是**快照**（固定在发布时的版本），之后继续迭代不会影响公开页，再次发布才更新（链接不变）。`DELETE` 取消发布。公开页只读，不需要 cookie，通过 `GET /api/p/:slug` 取数据。
- `GET /api/projects/:id/export` 下载 zip：不只是生成的文件，还带 `package.json`、Vite / Tailwind / TS 配置和入口，解压后 `npm install && npm run dev` 即可运行（已实测 install + build 通过）。

## 限流与预算（`backend/app/services/limits.py`）

数据全部从 `runs` 表算出，没有额外状态要同步。从便宜到贵依次检查：

1. `DAILY_RUN_LIMIT`：全局每个 UTC 日的 run 数上限（用免费模型时保护共享的每日额度）。
2. `DAILY_BUDGET_USD`：全局每日预算，由记录的 token 数 × `LLM_PRICE_*` 估算。
3. `RATE_LIMIT_PER_HOUR`：每个匿名 ID 每小时的生成/修改次数；同一 IP 为其 3 倍（同一出口 IP 下可能有多人）。自动修复不计入个人限额，但计入全局限额。

超限返回 `429` + `Retry-After`，页面直接显示中文提示。IP 取 `X-Forwarded-For` 从右数第 `TRUSTED_PROXY_HOPS` 个（最左边的值可被客户端伪造）。
已知近似：token 在 run 结束时才记录，并发请求可能略微超出限额；要精确需换 Redis 计数。

## CI 与锁文件

`.github/workflows/ci.yml` 在每次推送时跑：后端 ruff + pytest、前端类型检查 + 构建、以及**构建部署用的 Docker 镜像并对着真实 Postgres 冒烟**（健康检查、前端托管、SPA 回退、完整的 create + SSE 流程）。

`backend/uv.lock` 和 `frontend/package-lock.json` 必须指向公共源（`pypi.org` / `registry.npmjs.org`）：`pyproject.toml` 与 `frontend/.npmrc` 已显式声明，防止开发者本机配置的私有镜像地址被写进锁文件（那样公网构建会 401，还会泄漏内部域名）。

## 部署

镜像与平台无关（读取 `$PORT`，健康检查 `/api/health`），只需设置环境变量，见 `.env.example`。

**零成本方案**：Render 免费 Web 服务（`render.yaml`，无需信用卡）+ Neon 免费 Postgres + OpenRouter `:free` 模型。
- Render 免费实例闲置 15 分钟休眠，唤醒约 1 分钟；可用 cron-job.org 每 10 分钟请求 `/api/health` 保活。
- 免费模型约 50 次请求/天（账号级），一次生成消耗 2–8 次；按 `.env.example` 末尾的预设限制 `DAILY_RUN_LIMIT`。
- 不要用 Render 自带的免费 Postgres（30 天过期）。

**Railway**：新账号有一次性 $5 / 30 天试用额度（无需信用卡）；`railway.json` 已配置，Postgres 用其插件。
