#!/usr/bin/env bash
# 端到端冒烟：compose 起全量服务 → 健康检查 → 建端点/数据集/任务 → 等完成 → 查报告。
# 用法：bash scripts/smoke.sh   （前置：docker compose 可用）
set -euo pipefail
cd "$(dirname "$0")/.."

API=http://localhost:8000/api/v1
TOKEN=${API_TOKEN:-dev-token}
AUTH="Authorization: Bearer ${TOKEN}"

echo "==> 启动依赖"
docker compose up -d --build

echo "==> 等待 API 就绪"
for i in $(seq 1 60); do
  curl -sf http://localhost:8000/healthz > /dev/null && break
  sleep 2
done
curl -sf http://localhost:8000/healthz || { echo "API 未就绪"; exit 1; }

echo "==> 检查控制台页面"
curl -sf http://localhost:8000/tasks | grep -q '<div id="root">' || { echo "控制台页面没有随 API 一起提供"; exit 1; }

echo "==> 创建数据集 + 版本"
DS=$(curl -sf -X POST "$API/datasets" -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"name":"smoke-ds","type":"qa"}' | python -c 'import sys,json;print(json.load(sys.stdin)["id"])')
VER=$(curl -sf -X POST "$API/datasets/$DS/versions" -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"samples":[{"input":{"question":"1+1=?"},"reference":{"answer":"2"}}],"commit_msg":"smoke"}' \
  | python -c 'import sys,json;print(json.load(sys.stdin)["id"])')

echo "==> 创建模型端点（需环境变量 SMOKE_BASE_URL 指向一个 OpenAI 兼容服务）"
: "${SMOKE_BASE_URL:?请设置 SMOKE_BASE_URL，如 http://host.docker.internal:11434/v1}"
EP_ID=$(curl -sf -X POST "$API/model-endpoints" -H "$AUTH" -H 'Content-Type: application/json' \
  -d "{\"name\":\"smoke-ep\",\"base_url\":\"$SMOKE_BASE_URL\",\"model\":\"${SMOKE_MODEL:-qwen2.5:7b}\"}" \
  | python -c 'import sys,json;print(json.load(sys.stdin)["id"])')

echo "==> 创建规则评分器 + 任务"
GRADER=$(curl -sf -X POST "$API/graders" -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"name":"smoke-rule","type":"rule","config":{"must_not_match":["ERROR"]}}' \
  | python -c 'import sys,json;print(json.load(sys.stdin)["id"])')
TASK=$(curl -sf -X POST "$API/eval-tasks" -H "$AUTH" -H 'Content-Type: application/json' \
  -d "{\"name\":\"smoke\",\"dataset_version_id\":\"$VER\",\"endpoint_id\":\"$EP_ID\",\"graders\":[{\"grader_id\":\"$GRADER\"}]}" \
  | python -c 'import sys,json;print(json.load(sys.stdin)["id"])')

echo "==> 轮询任务 $TASK"
for i in $(seq 1 60); do
  STATUS=$(curl -sf "$API/eval-tasks/$TASK" -H "$AUTH" | python -c 'import sys,json;print(json.load(sys.stdin)["status"])')
  echo "  status=$STATUS"
  [ "$STATUS" = "done" ] && break
  case "$STATUS" in
    failed|cancelled|paused)
      echo "任务未正常完成：status=$STATUS"
      curl -sf "$API/eval-tasks/$TASK" -H "$AUTH"; echo
      exit 1 ;;
  esac
  sleep 5
done

# 轮询次数用完也必须确认真的跑完了，不能直接宣布通过
if [ "$STATUS" != "done" ]; then
  echo "超时：任务 5 分钟内未完成（最后 status=$STATUS）"
  exit 1
fi

echo "==> 检查逐样本结果"
N_RESULTS=$(curl -sf "$API/eval-tasks/$TASK/results" -H "$AUTH" \
  | python -c 'import sys,json;print(len(json.load(sys.stdin)["items"]))')
if [ "$N_RESULTS" -lt 1 ]; then
  echo "任务 done 但没有任何评分结果"
  exit 1
fi

echo "==> 冒烟通过（评分结果 $N_RESULTS 条）"
