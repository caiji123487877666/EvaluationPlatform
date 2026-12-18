import { ClockCircleOutlined, ExclamationCircleFilled, LoadingOutlined } from "@ant-design/icons";
import { Link } from "react-router-dom";
import { useTaskAutoGate, type Task } from "../api/hooks";
import { fmtTime, shortId } from "../format";
import { tokens } from "../theme";
import { DiffRange, diffDomain, GateBadge, IconLabel } from "./DiffRange";

/** 报告页：任务完成后与创建时选定的基线自动比较的结果 */
export function TaskGatePanel({ task }: { task: Task }) {
  const baselineId = task.gate_baseline_id ?? "";
  const done = task.status === "done";
  const { data: run } = useTaskAutoGate(task.id, !!baselineId, done);
  if (!baselineId) return null;

  const check = run?.check;
  const name = run?.baseline_name ?? shortId(baselineId);
  const link = check ? `/baselines/${baselineId}?check=${check.id}` : `/baselines/${baselineId}`;

  let body;
  if (check) {
    body = (
      <div style={{ display: "flex", alignItems: "center", gap: "8px 24px", flexWrap: "wrap" }}>
        <GateBadge pass={check.pass} />
        <div style={{ flex: "1 1 360px", maxWidth: 560 }}>
          <DiffRange
            diff={check.comparison}
            domain={diffDomain([check.comparison], check.effect_threshold)}
            threshold={check.effect_threshold}
            label="本任务 − 基线"
          />
        </div>
        <Link to={link}>查看依据</Link>
      </div>
    );
  } else if (run?.status === "skipped") {
    body = (
      <IconLabel
        icon={<ExclamationCircleFilled />}
        color={tokens.status.warning}
        text={tokens.status.warningText}
      >
        <span style={{ whiteSpace: "normal" }}>没能执行：{run.reason}</span>
      </IconLabel>
    );
  } else if (done) {
    body = (
      <IconLabel icon={<LoadingOutlined />} color={tokens.status.neutral} text={tokens.inkSecondary}>
        {run?.status === "running" ? "正在检查" : "等待检查"}
      </IconLabel>
    );
  } else {
    body = (
      <IconLabel icon={<ClockCircleOutlined />} color={tokens.status.neutral} text={tokens.inkSecondary}>
        {task.status === "failed" || task.status === "cancelled"
          ? "任务没有完成，不做门禁"
          : "任务完成后会自动检查"}
      </IconLabel>
    );
  }

  return (
    <section className="panel" aria-labelledby="gate-h">
      <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <h2 id="gate-h" className="panel-title" style={{ margin: 0 }}>
          自动门禁
        </h2>
        <span className="muted" style={{ fontSize: 13 }}>
          对比基线 <Link to={link}>{name}</Link>
        </span>
        {(check || run?.status === "skipped") && (
          <span className="faint num" style={{ fontSize: 12, marginLeft: "auto" }}>
            {fmtTime(check?.created_at ?? run?.updated_at)}
          </span>
        )}
      </div>
      <div style={{ marginTop: 12 }}>{body}</div>
    </section>
  );
}
