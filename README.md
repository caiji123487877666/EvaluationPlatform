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
alembic upgrade head   # 或本地开发用 python -m app.bootstrap

# 4. 起服务
uvicorn app.main:app --reload          # API :8000
arq app.worker.WorkerSettings          # Worker（另开终端）

# 5. 跑测试
pytest
```

端到端冒烟（compose 全量环境）：`scripts/smoke.sh`

## CLI

```bash
evalctl datasets create ...   # 数据集上传
evalctl tasks create ...      # 创建评测任务
evalctl tasks get <id>        # 查询状态/进度
evalctl baselines check ...   # 基线回归门禁
```

## 关键口径（改动前请先读）

- **聚合唯一入口**：`app/aggregation.py::aggregate_per_sample`。报告（worker.aggregate_task）与
  门禁（api/baselines.py、api/compare.py）共用，规则一票否决记 0、质量分按
  `TaskGrader.weight` 加权、评分器 error 不计入、推理失败样本记 0。两处分数必须一致，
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
badcase 导出、控制台前端。
