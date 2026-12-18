import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Empty, InputNumber, Modal, Progress, Segmented, Space, Table, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ApiError } from "../api/client";
import {
  isActive,
  useCancelTask,
  useCloneTask,
  useProgress,
  useResumeTask,
  useTasks,
  type Task,
  type TaskStatus,
} from "../api/hooks";
import { ScoreRange } from "../components/ScoreRange";
import { StatusBadge } from "../components/StatusBadge";
import { compareLink, fmtInt, fmtTime, MAX_COMPARE, shortId, taskName, tierLabel } from "../format";

const FILTERS: { label: string; value: string; statuses?: TaskStatus[] }[] = [
  { label: "全部", value: "all" },
  { label: "进行中", value: "active", statuses: ["pending", "running"] },
  { label: "需要处理", value: "attention", statuses: ["paused", "failed"] },
  { label: "已完成", value: "done", statuses: ["done"] },
];

function phaseText(p: {
  phase: string;
  generation: { done: number; total: number };
  scoring: { done: number; total: number };
}) {
  if (p.phase === "generate") return { label: "生成", ...p.generation };
  if (p.phase === "score") return { label: "评分", ...p.scoring };
  return { label: "汇总", done: 1, total: 1 };
}

function RunningProgress({ task }: { task: Task }) {
  const { data } = useProgress(task.id, isActive(task.status));
  if (!data) return null;
  const ph = phaseText(data);
  const percent = ph.total ? Math.floor((ph.done / ph.total) * 100) : 0;
  return (
    <div style={{ width: 150, marginTop: 4 }}>
      <Progress percent={percent} size="small" showInfo={false} />
      <div className="num faint" style={{ fontSize: 12 }}>
        {ph.label} {fmtInt(ph.done)} / {fmtInt(ph.total)}
      </div>
    </div>
  );
}

export default function TaskListPage() {
  const navigate = useNavigate();
  const { message, modal } = App.useApp();
  const [sp, setSp] = useSearchParams();
  const filter = FILTERS.find((f) => f.value === sp.get("status"))?.value ?? "all";
  const [selected, setSelected] = useState<Task[]>([]); // 按勾选顺序，第一个是锚点
  const [cursors, setCursors] = useState<(string | undefined)[]>([undefined]);
  const statuses = FILTERS.find((f) => f.value === filter)?.statuses;
  const { data, isLoading, error } = useTasks(statuses, cursors[cursors.length - 1]);
  const cancel = useCancelTask();
  const resume = useResumeTask();
  const clone = useCloneTask();
  const [resumeTarget, setResumeTarget] = useState<Task | null>(null);
  const [budget, setBudget] = useState<number | null>(null);

  const fail = (e: unknown) => message.error(e instanceof ApiError ? e.message : "操作失败，请重试");

  /** 不能勾选的原因；null 表示可以勾选 */
  const blockReason = (t: Task): string | null => {
    if (selected.some((s) => s.id === t.id)) return null;
    if (t.status !== "done") return "只有已完成的任务能对比";
    if (selected.length && t.dataset_version_id !== selected[0].dataset_version_id)
      return "与已选任务的数据集版本不同，不能对比";
    if (selected.length >= MAX_COMPARE) return `一次最多对比 ${MAX_COMPARE} 个任务`;
    return null;
  };

  const columns: ColumnsType<Task> = [
    {
      title: "任务",
      key: "task",
      render: (_, t) => (
        <div style={{ minWidth: 220 }}>
          <div style={{ fontWeight: 600 }}>{t.name || `任务 ${shortId(t.id)}`}</div>
          <div className="faint" style={{ fontSize: 12, marginTop: 2 }}>
            <span className="num">{shortId(t.id)}</span>
            <span style={{ marginLeft: 12 }}>{t.model ?? "—"}</span>
            <span style={{ marginLeft: 12 }}>数据集 v{t.dataset_version ?? "?"}</span>
            {t.generation_source_id && <span style={{ marginLeft: 12 }}>重评分</span>}
          </div>
        </div>
      ),
    },
    {
      title: "状态",
      key: "status",
      width: 190,
      render: (_, t) => (
        <div>
          {t.error && (t.status === "failed" || t.status === "paused") ? (
            <Tooltip title={t.error}>
              <span>
                <StatusBadge status={t.status} />
              </span>
            </Tooltip>
          ) : (
            <StatusBadge status={t.status} />
          )}
          {isActive(t.status) && <RunningProgress task={t} />}
        </div>
      ),
    },
    {
      title: "总分（95% 置信区间）",
      key: "overall",
      width: 260,
      render: (_, t) =>
        t.overall && t.overall.n > 0 ? (
          <ScoreRange mean={t.overall.mean} low={t.overall.ci_low} high={t.overall.ci_high} n={t.overall.n} />
        ) : (
          <span className="faint">—</span>
        ),
    },
    {
      title: "规模",
      key: "scale",
      width: 120,
      render: (_, t) => (
        <span className="muted">
          {tierLabel(t.tier)}
          {t.n_runs > 1 && <span className="num"> ×{t.n_runs}</span>}
        </span>
      ),
    },
    {
      title: "Token",
      key: "tokens",
      width: 100,
      align: "right",
      render: (_, t) => (
        <span className="num muted">{fmtInt(t.cost_stats?.tokens_used as number | undefined)}</span>
      ),
    },
    {
      title: "创建时间",
      dataIndex: "created_at",
      width: 120,
      render: (v: string) => <span className="num muted">{fmtTime(v)}</span>,
    },
    {
      title: "",
      key: "actions",
      width: 150,
      render: (_, t) => (
        <Space size={4} onClick={(e) => e.stopPropagation()}>
          {t.status === "paused" && (
            <Button
              size="small"
              type="text"
              onClick={() => {
                setBudget(null);
                setResumeTarget(t);
              }}
            >
              恢复
            </Button>
          )}
          {(isActive(t.status) || t.status === "paused") && (
            <Button
              size="small"
              type="text"
              danger
              onClick={() =>
                modal.confirm({
                  title: "取消这个任务？",
                  content: "已完成的推理和评分会保留，但任务不会再继续，也不会产出报告。",
                  okText: "取消任务",
                  okButtonProps: { danger: true },
                  cancelText: "不取消",
                  onOk: () =>
                    cancel
                      .mutateAsync(t.id)
                      .then(() => message.success("任务已取消"))
                      .catch(fail),
                })
              }
            >
              取消
            </Button>
          )}
          {!t.generation_source_id && (
            <Button
              size="small"
              type="text"
              onClick={() =>
                clone
                  .mutateAsync(t.id)
                  .then((n) => message.success(`已按相同配置新建任务 ${shortId(n.id)}`))
                  .catch(fail)
              }
            >
              再跑一次
            </Button>
          )}
        </Space>
      ),
    },
  ];

  return (
    <div className="page">
      <div style={{ display: "flex", alignItems: "center", gap: 16, marginBottom: 20, flexWrap: "wrap" }}>
        <h1 className="page-title">评测任务</h1>
        <Segmented
          options={FILTERS.map((f) => ({ label: f.label, value: f.value }))}
          value={filter}
          onChange={(v) => {
            setSp(v === "all" ? {} : { status: String(v) }, { replace: true });
            setCursors([undefined]);
          }}
        />
        <Button
          type="primary"
          icon={<PlusOutlined />}
          style={{ marginLeft: "auto" }}
          onClick={() => navigate("/tasks/new")}
        >
          新建任务
        </Button>
      </div>

      <div className="panel" style={{ padding: 0, overflow: "hidden" }}>
        <Table<Task>
          rowKey="id"
          rowSelection={{
            hideSelectAll: true,
            preserveSelectedRowKeys: true,
            selectedRowKeys: selected.map((s) => s.id),
            onSelect: (t, on) =>
              setSelected((prev) => (on ? [...prev, t] : prev.filter((s) => s.id !== t.id))),
            onCell: () => ({ onClick: (e) => e.stopPropagation() }),
            getCheckboxProps: (t) => ({
              disabled: blockReason(t) !== null,
              title: blockReason(t) ?? undefined,
              "aria-label": `选择 ${taskName(t)} 用于对比`,
            }),
          }}
          columns={columns}
          dataSource={data?.items ?? []}
          loading={isLoading}
          pagination={false}
          scroll={{ x: 1000 }}
          rowClassName={() => "clickable-row"}
          onRow={(t) => ({ onClick: () => navigate(`/tasks/${t.id}`) })}
          locale={{
            emptyText: error ? (
              <Empty description={error instanceof ApiError ? error.message : "加载失败"} />
            ) : (
              <Empty
                description={
                  filter === "all"
                    ? "还没有评测任务。用 evalctl task run 提交第一个任务。"
                    : "没有符合条件的任务"
                }
              />
            ),
          }}
        />
      </div>

      {/* 放在表格下方并吸底：出现时不会把正在勾选的行顶下去 */}
      {selected.length > 0 && (
        <div
          className="panel"
          style={{
            display: "flex",
            alignItems: "center",
            gap: 12,
            flexWrap: "wrap",
            padding: "10px 20px",
            marginTop: 12,
            position: "sticky",
            bottom: 16,
            zIndex: 2,
          }}
        >
          <span>
            已选 <span className="num">{selected.length}</span> 个任务
          </span>
          <span className="muted">锚点：{taskName(selected[0])}</span>
          {selected.length < 2 && <span className="faint">再选至少 1 个同数据集版本的任务</span>}
          <Space style={{ marginLeft: "auto" }}>
            <Button onClick={() => setSelected([])}>清除</Button>
            <Button
              type="primary"
              disabled={selected.length < 2}
              onClick={() => navigate(compareLink(selected.map((s) => s.id)))}
            >
              对比
            </Button>
          </Space>
        </div>
      )}

      <div style={{ display: "flex", justifyContent: "center", gap: 8, marginTop: 16 }}>
        {cursors.length > 1 && <Button onClick={() => setCursors((c) => c.slice(0, -1))}>上一页</Button>}
        {data?.next_cursor && (
          <Button onClick={() => setCursors((c) => [...c, data.next_cursor ?? undefined])}>下一页</Button>
        )}
      </div>

      <Modal
        open={!!resumeTarget}
        title="恢复任务"
        okText="恢复"
        cancelText="取消"
        confirmLoading={resume.isPending}
        onCancel={() => setResumeTarget(null)}
        onOk={() =>
          resumeTarget &&
          resume
            .mutateAsync({ taskId: resumeTarget.id, newBudget: budget ?? undefined })
            .then(() => {
              message.success("任务已恢复，会从中断处继续");
              setResumeTarget(null);
            })
            .catch(fail)
        }
      >
        <p className="muted" style={{ marginTop: 0 }}>
          {resumeTarget?.error}
        </p>
        <p style={{ marginBottom: 8 }}>
          已用{" "}
          <span className="num">{fmtInt(resumeTarget?.cost_stats?.tokens_used as number | undefined)}</span>{" "}
          tokens。 如果是成本护栏暂停的，需要调高预算：
        </p>
        <InputNumber
          style={{ width: "100%" }}
          min={1}
          step={10000}
          placeholder="新的 token 预算（不填则沿用原预算）"
          value={budget}
          onChange={(v) => setBudget(v)}
        />
      </Modal>
    </div>
  );
}
