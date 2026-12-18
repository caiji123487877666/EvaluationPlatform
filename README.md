# Eval Platform — AI 大模型评测平台（内部）

方案文档：`llm-eval-platform-proposal/llm-eval-platform-proposal.html`（v1.2）

## 快速开始

```bash
# 1. 起依赖（Postgres / Redis / MinIO）
docker compose up -d postgres redis minio

# 2. 配置环境变量
cp .env.example .env   # 填 MASTER_KEY（Fernet 密钥）、API_TOKEN 等

# 3. 安装依赖并建表
cd backend
pip install -e ".[dev]"
python -m app.bootstrap   # 建 MinIO bucket
alembic upgrade head     # 建表（唯一入口，不要用 create_all）

# 4. 起服务
uvicorn app.main:app --reload          # API :8000
arq app.worker.WorkerSettings          # Worker（另开终端）

# 5. 跑测试
pytest
```

端到端冒烟（compose 全量环境）：`scripts/smoke.sh`

## 控制台（Web 前端）

React + Vite + TypeScript + Ant Design，代码在 `frontend/`。目前包含：登录、任务列表、新建任务、任务报告（含按标签切片）、逐样本下钻、多任务对比（含按标签对比）、基线与审批。

```bash
# 先建一个登录账号（交互式输入密码，至少 8 位）
cd backend
python -m app.users add alice --display-name "王晓雯"

# 本地开发：另开终端，API 跑在 :8000 时
cd frontend
npm install
npm run dev            # http://localhost:5173 ，/api 自动代理到 :8000
```

- **部署**：`docker compose up -d --build` 会在镜像里构建前端，由 API 进程直接提供页面，
  打开 http://localhost:8000 即可，不需要单独的前端服务。
- **接口类型**：前端类型由后端 OpenAPI 生成（`frontend/src/api/schema.d.ts`，已提交）。
  后端改了接口字段后执行 `npm run gen:api`，`npm run typecheck` 会指出所有需要跟着改的地方。
  优先用仓库里的 `.venv`，没有时 Windows 调用 `python`、其他系统调用 `python3`，可用环境变量 `PYTHON` 指定。
- **账号**：CLI / CI 继续用 `API_TOKEN`（服务身份）。控制台用户名密码登录换 JWT；
  更换基线必须由两个不同的登录账号先后完成「提案」和「复核」，服务 Token 不能参与。
  同一条基线同时只能有一个待复核提案；通过、驳回、撤回都会写入审批历史。
- **门禁历史**：每次给出结论的门禁检查（页面手动运行、CLI / CI 或自动执行）都写入 `baseline_checks`（迁移 0003），
  升级后先执行 `alembic upgrade head`（当前到 0004），否则门禁接口会报错。
- **按标签切片**：报告页和对比页按样本的 `tags` 分组，每组单独算置信区间。列表型标签的每个值各算一组，
  没有该标签的样本归入「未标注」；取值超过 50 种时只显示样本最多的 50 组。少于 30 个样本的组区间很宽，仅供参考。
- **自动门禁与通知**：新建任务时可选一条同数据集版本、同层级的基线，任务完成后 Worker 自动做一次门禁检查
  （`triggered_by = auto`，结果显示在报告页）。执行状态记在 `auto_gate_runs`（迁移 0004）：同一任务只会执行一次；
  没能比较时记下原因，报告页直接显示；Worker 每 5 分钟补一次漏掉或中途中断的检查。配置 `NOTIFY_WEBHOOK_URL` 后，未通过或没能执行时发群消息，
  `NOTIFY_WEBHOOK_KIND` 取 `feishu` / `dingtalk` / `wecom` / `generic`；`NOTIFY_ON_PASS=true` 时通过也发；
  `CONSOLE_BASE_URL` 用于消息里的链接。钉钉 / 企业微信机器人若开了关键词校验，关键词用「门禁」。
  任务失败或暂停（成本护栏、限流重试耗尽）时也会通知，`NOTIFY_TASK_EVENTS=false` 可关闭。
  通知发送失败只记日志，不影响门禁结论。
- **保留用户名**：`service`（CLI / CI）和 `auto`（自动执行）在记录里有特殊含义，不能作为登录账号。
- **幂等键**：`Idempotency-Key` 与请求内容绑定，同一个键换了内容提交会返回 422。
- **对比口径**：对比页只用所有任务都有分数的共同样本，总分可能与单任务报告略有不同。
- **设计约定**：所有分数都用「区间条」展示（浅色带是 95% 置信区间，深色点是均值），
  不展示裸分；状态颜色总是配图标和文字。改界面前先看 `frontend/src/theme.ts`。

## CLI

```bash
evalctl dataset create faq --type qa                     # 建数据集
evalctl dataset upload <dataset_id> samples.jsonl --msg "首版"   # 上传一个版本（JSONL）
evalctl endpoint add qwen http://host/v1 qwen-plus --api-key sk-...
evalctl grader add fmt rule --config '{"must_match":["。"]}'
evalctl task run <version_id> <endpoint_id> <grader_id> --tier smoke
evalctl task status <task_id>                            # 查询状态
evalctl task resume <task_id> --budget 200000            # 恢复暂停的任务，可调高预算
evalctl task rescore <task_id> <grader_id>               # 只重跑评分
evalctl task compare id1,id2
evalctl baseline create main-v1 <task_id>
evalctl baseline check <baseline_id> <candidate_task_id> # CI 门禁：显著劣化退出码 1
# 更换基线需两人审批：POST /api/v1/baselines/{id}:propose（提案）→ 另一账号 :approve（复核）
```

## 关键口径（改动前请先读）

- **聚合唯一入口**：`app/aggregation.py::load_task_scores`（内部调用 `aggregate_per_sample`）。报告（worker.aggregate_task）与
  门禁（api/baselines.py、api/compare.py）共用，规则一票否决记 0、质量分按
  `TaskGrader.weight` 加权、评分器 error 不计入、推理失败样本记 0；纯规则任务规则全过记 1.0；
  限流（RATE_LIMITED）不记 0，由 Worker 自动重试，超过 3 轮暂停等 resume。两处分数必须一致，
  由 `backend/tests/test_aggregation.py` 保证。
- **确定性抽样**：样本查询带 `order_by(Sample.id)`，冒烟层在同一有序序列上以
  `Random(42)` 抽样，基线与候选比的一定是同一批样本。
- **不可变快照**：任务创建时冻结端点全部运行配置（base_url/model/rpm/合并后的
  params）、评分器版本、脱敏开关；Worker 只读快照，密钥除外。
- **两阶段分离**：生成产物落 MinIO + `generations` 表，重评分零重复推理；
  `(task_id, sample_id, run_index)`、`(generation_id, grader_id)` 唯一约束保证重放幂等。
- **脱敏时机**：默认只在数据集导入时脱敏一次；出站脱敏按 `Dataset.mask_outbound` 开关，
  避免改写评测输入导致失败归因失真。

## 已知取舍（与方案的偏差）

- **评测内核暂为自研实现**（rule/similarity/judge 三个评分器 + GraderProtocol 抽象），
  未接 Inspect/DeepEval；P0 选型结论出来后可在 protocol 层接入替换，不影响数据模型与 API。
  LLM 客户端同为自研（OpenAI 兼容）， LiteLLM 接入同样留待 P0。
- IP 脱敏对「四段全为个位数」的串（1.2.3.4 / 8.8.8.8）不脱敏 —— 与版本号无法可靠区分，
  选择宁漏不错改评测输入。

## P2 待办

embedding 相似度（pgvector）、Judge pairwise 交换顺序各评一次、人工复核抽样入口、
badcase 导出；控制台后续页面（数据集与评分器管理）；基线分数趋势。
