import { CheckCircleFilled, CloseCircleFilled, RollbackOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Breadcrumb,
  Button,
  Checkbox,
  Empty,
  Form,
  Input,
  Modal,
  Segmented,
  Skeleton,
  Table,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { errorText } from "../api/client";
import {
  useBaseline,
  useGateChecks,
  usePropose,
  useRunGateCheck,
  type ApprovalRecord,
  type Baseline,
  type GateCheck,
  type TaskBrief,
} from "../api/hooks";
import { DiffRange, diffDomain, GateBadge, IconLabel } from "../components/DiffRange";
import { ProposalPanel } from "../components/ProposalPanel";
import { ScoreBar } from "../components/ScoreRange";
import { BriefScore, TaskPicker } from "../components/TaskPicker";
import { compareLink, fmtDelta, fmtTime, sampleLink, shortId, taskName, tierLabel } from "../format";
import { tokens } from "../theme";

const PAGE = 20;

const TaskLink = ({ id, task }: { id?: string | null; task?: TaskBrief | null }) =>
  id ? (
    <Link to={`/tasks/${id}`}>{task ? taskName(task) : shortId(id)}</Link>
  ) : (
    <span className="faint">—</span>
  );

const actor = (name: string) =>
  name === "service" ? "CLI / CI" : name === "auto" ? "自动（任务完成后）" : name || "—";

function explain(c: GateCheck) {
  if (!c.pass) return "候选显著更差，且平均差距超过阈值，门禁拦截。";
  if (c.comparison.ci_high < 0) return "候选确实略差（区间全部低于 0），但平均差距没有超过阈值，放行。";
  if (c.comparison.ci_low > 0) return "候选显著更好。";
  return "差值区间包含 0，没有证据表明候选更差。";
}

/** 一次检查的依据：为什么通过 / 拦截，以及掉分最多的样本 */
function CheckDetail({ check }: { check: GateCheck }) {
  const worse = check.evidence_top_badcases.filter((e) => e.delta < 0);
  return (
    <div style={{ padding: "4px 8px 8px" }}>
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginBottom: 12 }}>
        <span>{explain(check)}</span>
        <Link to={compareLink([check.baseline_task_id, check.candidate_task_id])}>查看完整对比</Link>
      </div>
      {worse.length > 0 ? (
        <Table
          size="small"
          rowKey="sample_id"
          pagination={false}
          dataSource={worse}
          columns={[
            {
              title: "掉分最多的样本",
              key: "id",
              render: (_, e) => (
                <Link className="num" to={sampleLink(check.candidate_task_id, e.sample_id)}>
                  {shortId(e.sample_id)}
                </Link>
              ),
            },
            { title: "基线", key: "b", width: 160, render: (_, e) => <ScoreBar score={e.baseline} /> },
            { title: "候选", key: "c", width: 160, render: (_, e) => <ScoreBar score={e.candidate} /> },
            {
              title: "差距",
              key: "d",
              width: 100,
              align: "right",
              render: (_, e) => <span className="num">{fmtDelta(e.delta, 2)}</span>,
            },
          ]}
        />
      ) : (
        <span className="faint">没有掉分的样本。</span>
      )}
    </div>
  );
}

function GatePanel({ baseline }: { baseline: Baseline }) {
  const { message } = App.useApp();
  const [sp, setSp] = useSearchParams();
  const [candidate, setCandidate] = useState<string>();
  const run = useRunGateCheck(baseline.id);
  const result = (["pass", "fail"] as const).find((r) => r === sp.get("result"));
  const page = Math.max(1, Math.floor(Number(sp.get("page"))) || 1);
  const open = sp.get("check") ?? undefined;
  const { data, isLoading, error } = useGateChecks(baseline.id, {
    result,
    offset: (page - 1) * PAGE,
    limit: PAGE,
  });
  const update = (patch: Record<string, string | undefined>) => {
    const next = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(patch)) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    setSp(next, { replace: true });
  };
  const items = data?.items ?? [];
  const domain = diffDomain(
    items.map((c) => c.comparison),
    Math.max(0, ...items.map((c) => c.effect_threshold)),
  );

  const columns: ColumnsType<GateCheck> = [
    { title: "结果", key: "pass", width: 110, render: (_, c) => <GateBadge pass={c.pass} /> },
    {
      title: "候选任务",
      key: "cand",
      render: (_, c) => (
        <div style={{ minWidth: 140 }}>
          <span onClick={(e) => e.stopPropagation()}>
            <TaskLink id={c.candidate_task_id} task={c.candidate_task} />
          </span>
          {c.baseline_task_id !== baseline.task_id && (
            <div className="faint" style={{ fontSize: 12 }}>
              当时的基线：{c.baseline_task ? taskName(c.baseline_task) : shortId(c.baseline_task_id)}
            </div>
          )}
        </div>
      ),
    },
    {
      title: "候选 − 基线（95% 置信区间）",
      key: "diff",
      width: 380,
      render: (_, c) => <DiffRange diff={c.comparison} domain={domain} threshold={c.effect_threshold} />,
    },
    { title: "触发", key: "by", width: 150, render: (_, c) => actor(c.triggered_by) },
    {
      title: "时间",
      key: "at",
      width: 120,
      render: (_, c) => <span className="num muted">{fmtTime(c.created_at)}</span>,
    },
  ];

  const runCheck = async () => {
    if (!candidate || !baseline.tier) return;
    try {
      const c = await run.mutateAsync({ candidate_task_id: candidate, tier: baseline.tier });
      // 清掉筛选并展开刚跑出的结果，保证它一定可见
      update({ check: c.id, page: undefined, result: undefined });
      if (c.pass) message.success("门禁通过");
      else message.warning("门禁未通过：显著劣化");
    } catch (e) {
      message.error(errorText(e));
    }
  };

  return (
    <section className="panel" aria-labelledby="gate-h">
      <h2 id="gate-h" className="panel-title">
        门禁检查
      </h2>
      <p className="panel-note">
        候选显著更差，且平均差距超过 {baseline.effect_threshold} 才会拦截。图中实线是 0，虚线是阈值。
      </p>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 16 }}>
        <TaskPicker
          style={{ flex: "1 1 280px", maxWidth: 480 }}
          placeholder="选择候选任务（同数据集版本、同层级）"
          value={candidate}
          onChange={setCandidate}
          datasetVersionId={baseline.dataset_version_id ?? undefined}
          tier={baseline.tier ?? undefined}
          exclude={[baseline.task_id]}
        />
        <Button
          type="primary"
          disabled={!candidate || !baseline.tier}
          loading={run.isPending}
          onClick={() => void runCheck()}
        >
          运行检查
        </Button>
        <Segmented
          style={{ marginLeft: "auto" }}
          value={result ?? "all"}
          onChange={(v) =>
            update({ result: v === "all" ? undefined : String(v), page: undefined, check: undefined })
          }
          options={[
            { label: "全部", value: "all" },
            { label: "通过", value: "pass" },
            { label: "显著劣化", value: "fail" },
          ]}
        />
      </div>
      <Table<GateCheck>
        rowKey="id"
        size="middle"
        columns={columns}
        dataSource={items}
        loading={isLoading}
        scroll={{ x: 960 }}
        rowClassName={() => "clickable-row"}
        expandable={{
          expandRowByClick: true,
          expandedRowKeys: open ? [open] : [],
          onExpand: (on, c) => update({ check: on ? c.id : undefined }),
          expandedRowRender: (c) => <CheckDetail check={c} />,
        }}
        pagination={{
          current: page,
          pageSize: PAGE,
          total: data?.total ?? 0,
          showSizeChanger: false,
          hideOnSinglePage: true,
          onChange: (p) => update({ page: p > 1 ? String(p) : undefined, check: undefined }),
        }}
        locale={{
          emptyText: (
            <Empty
              description={
                error ? errorText(error, "加载失败") : result ? "没有符合条件的检查" : "还没有检查记录"
              }
            />
          ),
        }}
      />
    </section>
  );
}

function Outcome({ outcome }: { outcome: ApprovalRecord["outcome"] }) {
  if (outcome === "approved")
    return (
      <IconLabel icon={<CheckCircleFilled />} color={tokens.status.good} text={tokens.status.goodText}>
        已通过
      </IconLabel>
    );
  if (outcome === "rejected")
    return (
      <IconLabel
        icon={<CloseCircleFilled />}
        color={tokens.status.critical}
        text={tokens.status.criticalText}
      >
        已驳回
      </IconLabel>
    );
  return (
    <IconLabel icon={<RollbackOutlined />} color={tokens.status.neutral} text={tokens.inkSecondary}>
      已撤回
    </IconLabel>
  );
}

const PersonAt = ({ who, at }: { who: string; at?: string | null }) => (
  <div>
    {who}
    <div className="faint num" style={{ fontSize: 12 }}>
      {fmtTime(at)}
    </div>
  </div>
);

function HistoryPanel({ history }: { history: ApprovalRecord[] }) {
  const columns: ColumnsType<ApprovalRecord> = [
    { title: "结果", key: "o", width: 100, render: (_, h) => <Outcome outcome={h.outcome} /> },
    {
      title: "变更",
      key: "change",
      render: (_, h) => (
        <div style={{ minWidth: 220 }}>
          <TaskLink id={h.from_task_id} task={h.from_task} /> → <TaskLink id={h.task_id} task={h.task} />
          {h.reason && (
            <div className="muted" style={{ fontSize: 13, marginTop: 2, whiteSpace: "pre-wrap" }}>
              {h.reason}
            </div>
          )}
        </div>
      ),
    },
    {
      title: "提案",
      key: "p",
      width: 150,
      render: (_, h) => <PersonAt who={h.proposer} at={h.proposed_at} />,
    },
    {
      title: "处理",
      key: "r",
      width: 150,
      render: (_, h) => <PersonAt who={h.reviewer} at={h.decided_at} />,
    },
  ];
  return (
    <section className="panel" aria-labelledby="hist-h">
      <h2 id="hist-h" className="panel-title" style={{ marginBottom: 12 }}>
        审批历史
      </h2>
      <Table<ApprovalRecord>
        rowKey="proposed_at"
        size="middle"
        columns={columns}
        dataSource={[...history].reverse()}
        pagination={{ pageSize: 10, hideOnSinglePage: true, showSizeChanger: false }}
        scroll={{ x: 700 }}
        locale={{ emptyText: <Empty description="还没有审批记录" /> }}
      />
    </section>
  );
}

function ProposeModal({
  baseline,
  open,
  onClose,
}: {
  baseline: Baseline;
  open: boolean;
  onClose: () => void;
}) {
  const { message } = App.useApp();
  const propose = usePropose(baseline.id);
  const [form] = Form.useForm<{ task_id: string; reason?: string }>();
  const [sameOnly, setSameOnly] = useState(true);
  return (
    <Modal
      open={open}
      title="提议更换基线"
      okText="提交提案"
      cancelText="取消"
      destroyOnHidden
      confirmLoading={propose.isPending}
      onCancel={onClose}
      onOk={() => form.submit()}
    >
      <p className="muted" style={{ marginTop: 0 }}>
        提交后需要另一个账号复核，通过前基线不会变。
      </p>
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        onFinish={(v) =>
          propose
            .mutateAsync({ task_id: v.task_id, reason: v.reason?.trim() ?? "" })
            .then(() => {
              message.success("提案已提交，等待复核");
              onClose();
            })
            .catch((e) => message.error(errorText(e)))
        }
      >
        <Form.Item
          name="task_id"
          label="换成哪个任务"
          rules={[{ required: true, message: "请选择任务" }]}
          style={{ marginBottom: 8 }}
        >
          <TaskPicker
            datasetVersionId={sameOnly ? (baseline.dataset_version_id ?? undefined) : undefined}
            tier={sameOnly ? (baseline.tier ?? undefined) : undefined}
            exclude={[baseline.task_id]}
          />
        </Form.Item>
        <Checkbox
          checked={sameOnly}
          style={{ marginBottom: 16 }}
          onChange={(e) => {
            setSameOnly(e.target.checked);
            form.resetFields(["task_id"]);
          }}
        >
          只看同数据集版本、同层级的任务
        </Checkbox>
        <Form.Item name="reason" label="理由">
          <Input.TextArea rows={3} maxLength={1000} placeholder="为什么要换，复核人会看到" />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export default function BaselineDetailPage() {
  const { baselineId = "" } = useParams();
  const { data: b, isLoading, error } = useBaseline(baselineId);
  const [proposing, setProposing] = useState(false);

  if (isLoading)
    return (
      <div className="page">
        <Skeleton active />
      </div>
    );
  if (error || !b)
    return (
      <div className="page">
        <Alert type="error" showIcon title={errorText(error, "基线加载失败")} />
      </div>
    );

  return (
    <div className="page">
      <Breadcrumb
        style={{ marginBottom: 12 }}
        items={[{ title: <Link to="/baselines">基线与审批</Link> }, { title: b.name }]}
      />
      <div style={{ display: "flex", alignItems: "center", gap: 16, marginBottom: 20 }}>
        <h1 className="page-title" style={{ flex: 1, minWidth: 0 }}>
          {b.name}
        </h1>
        {!b.pending && <Button onClick={() => setProposing(true)}>提议更换基线</Button>}
      </div>
      <div style={{ display: "grid", gap: 16, gridTemplateColumns: "minmax(0, 1fr)" }}>
        {b.pending ? (
          <ProposalPanel baseline={b} proposal={b.pending} />
        ) : (
          <section className="panel" aria-labelledby="cur-h">
            <h2 id="cur-h" className="panel-title">
              当前基线任务
            </h2>
            <div style={{ display: "flex", gap: "12px 40px", flexWrap: "wrap", alignItems: "center" }}>
              <div style={{ minWidth: 220 }}>
                <TaskLink id={b.task_id} task={b.task} />
                <div className="faint" style={{ fontSize: 12, marginTop: 2 }}>
                  {b.task?.model ?? "—"} · 数据集 v{b.task?.dataset_version ?? "?"} · {tierLabel(b.tier)}
                </div>
              </div>
              <div style={{ flex: "1 1 320px", maxWidth: 560 }}>
                <BriefScore task={b.task} size="md" />
              </div>
            </div>
          </section>
        )}
        {/* 换基线后重新挂载，清掉针对旧基线选中的候选任务 */}
        <GatePanel key={b.task_id} baseline={b} />
        <HistoryPanel history={b.history} />
      </div>
      <ProposeModal baseline={b} open={proposing} onClose={() => setProposing(false)} />
    </div>
  );
}
