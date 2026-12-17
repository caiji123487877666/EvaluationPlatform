import { ClockCircleOutlined } from "@ant-design/icons";
import { Alert, App, Button, Space, Tooltip } from "antd";
import { Link, useNavigate } from "react-router-dom";
import { errorText } from "../api/client";
import { useDecideProposal, useMe, type Baseline, type Proposal, type TaskBrief } from "../api/hooks";
import { compareLink, fmtTime, shortId, taskName, tierLabel } from "../format";
import { tokens } from "../theme";
import { IconLabel } from "./DiffRange";
import { BriefScore } from "./TaskPicker";

export const PendingBadge = () => (
  <IconLabel icon={<ClockCircleOutlined />} color={tokens.status.warning} text={tokens.status.warningText}>
    待复核
  </IconLabel>
);

function Side({ title, id, task }: { title: string; id: string; task?: TaskBrief | null }) {
  return (
    <div style={{ minWidth: 0 }}>
      <div className="faint" style={{ fontSize: 12 }}>
        {title}
      </div>
      <Link to={`/tasks/${id}`} style={{ fontWeight: 600 }}>
        {task ? taskName(task) : shortId(id)}
      </Link>
      <div className="faint" style={{ fontSize: 12, margin: "2px 0 6px" }}>
        {task?.model ?? "—"} · 数据集 v{task?.dataset_version ?? "?"} · {tierLabel(task?.tier)}
      </div>
      <BriefScore task={task} size="md" />
    </div>
  );
}

/** 待复核提案：提案人只能撤回，通过 / 驳回必须由另一个账号操作（后端同样会校验） */
export function ProposalPanel({
  baseline,
  proposal,
  linkToDetail = false,
}: {
  baseline: Baseline;
  proposal: Proposal;
  linkToDetail?: boolean;
}) {
  const { message, modal } = App.useApp();
  const navigate = useNavigate();
  const me = useMe();
  const decide = useDecideProposal(baseline.id);
  const mine = me.data?.username === proposal.proposer;
  const sameVersion =
    !!proposal.task && proposal.task.dataset_version_id === baseline.task?.dataset_version_id;
  const sameTier = proposal.task?.tier === baseline.task?.tier;
  const mismatch = [!sameVersion && "数据集版本", !sameTier && "层级"].filter(Boolean).join("和");

  const act = (approve: boolean, title: string, content: string, okText: string, done: string) =>
    modal.confirm({
      title,
      content,
      okText,
      cancelText: "再看看",
      okButtonProps: { danger: !approve },
      onOk: () =>
        decide
          .mutateAsync({ approve, proposedAt: proposal.proposed_at })
          .then(() => message.success(done))
          .catch((e) => message.error(errorText(e))),
    });

  return (
    <section className="panel" aria-label={`${baseline.name} 的待复核提案`}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap", marginBottom: 12 }}>
        <h2 className="panel-title" style={{ margin: 0 }}>
          {linkToDetail ? <Link to={`/baselines/${baseline.id}`}>{baseline.name}</Link> : "更换基线提案"}
        </h2>
        <PendingBadge />
        <span className="muted num" style={{ fontSize: 13 }}>
          {proposal.proposer} 提交于 {fmtTime(proposal.proposed_at)}
        </span>
        <Space style={{ marginLeft: "auto" }}>
          {sameVersion && (
            <Button type="link" onClick={() => navigate(compareLink([baseline.task_id, proposal.task_id]))}>
              查看对比
            </Button>
          )}
          {mine ? (
            <>
              <Button
                loading={decide.isPending}
                onClick={() =>
                  act(
                    false,
                    "撤回这个提案？",
                    "撤回会留在审批历史里，之后可以重新提案。",
                    "撤回提案",
                    "提案已撤回",
                  )
                }
              >
                撤回提案
              </Button>
              <Tooltip title="你是提案人，需要另一个账号来复核">
                <Button type="primary" disabled>
                  通过
                </Button>
              </Tooltip>
            </>
          ) : (
            <>
              <Button
                danger
                disabled={!me.data}
                loading={decide.isPending}
                onClick={() =>
                  act(
                    false,
                    "驳回这个提案？",
                    "基线保持不变，驳回会留在审批历史里。",
                    "驳回提案",
                    "提案已驳回",
                  )
                }
              >
                驳回
              </Button>
              <Button
                type="primary"
                disabled={!me.data}
                loading={decide.isPending}
                onClick={() =>
                  act(
                    true,
                    "通过并更换基线？",
                    `「${baseline.name}」会立即换成「${proposal.task ? taskName(proposal.task) : shortId(proposal.task_id)}」，之后的门禁检查都以它为准。`,
                    "通过并更换",
                    "基线已更换",
                  )
                }
              >
                通过
              </Button>
            </>
          )}
        </Space>
      </div>
      {mine && (
        <p className="muted" style={{ margin: "0 0 8px", fontSize: 13 }}>
          这是你的提案，需要另一个账号来复核。
        </p>
      )}
      <p style={{ margin: "0 0 16px", whiteSpace: "pre-wrap" }}>
        {proposal.reason || <span className="faint">没有填写理由</span>}
      </p>
      {mismatch && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          title={`提案任务与当前基线的${mismatch}不同，分数不能直接比较；通过后，候选任务也要换成同样的配置才能过门禁。`}
        />
      )}
      <div
        style={{
          display: "grid",
          gap: "16px 40px",
          gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))",
        }}
      >
        <Side title="当前基线" id={baseline.task_id} task={baseline.task} />
        <Side title="提议换成" id={proposal.task_id} task={proposal.task} />
      </div>
    </section>
  );
}
