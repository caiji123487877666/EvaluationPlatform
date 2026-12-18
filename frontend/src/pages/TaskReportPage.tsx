import { CheckCircleFilled, ExclamationCircleFilled, InfoCircleOutlined } from "@ant-design/icons";
import { Alert, App, Breadcrumb, Button, Progress, Segmented, Skeleton, Tag, Tooltip } from "antd";
import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ApiError } from "../api/client";
import {
  isActive,
  useCancelTask,
  useProgress,
  useReport,
  useTask,
  type Report,
  type SampleFlag,
} from "../api/hooks";
import { FLAG_META } from "../components/FlagTag";
import { TaskGatePanel } from "../components/GatePanel";
import { TaskSlicesPanel } from "../components/SlicesPanel";
import { ScoreHistogram, ScoreHistogramTable, type Bin } from "../components/ScoreHistogram";
import { ScoreRange } from "../components/ScoreRange";
import { StatusBadge } from "../components/StatusBadge";
import { fmtInt, fmtScore, fmtTime, graderTypeLabel, shortId, tierLabel } from "../format";
import { tokens } from "../theme";

function samplesLink(taskId: string, q: Record<string, string>) {
  return `/tasks/${taskId}/samples?${new URLSearchParams(q).toString()}`;
}

/** 数据质量：每一项都影响总分的可信度，非零时用状态色 + 图标提示，并可点进对应样本 */
function QualityStrip({ report, taskId }: { report: Report; taskId: string }) {
  // 按涉及的样本数计数，与样本页按标记筛选出的数量一致
  const counts = report.flag_counts ?? {};
  const items: { flag: SampleFlag; severity: "critical" | "warning" }[] = [
    { flag: "veto", severity: "critical" },
    { flag: "gen_failed", severity: "critical" },
    { flag: "grader_error", severity: "warning" },
    { flag: "missing", severity: "warning" },
    { flag: "high_variance", severity: "warning" },
  ];
  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
        borderTop: `1px solid ${tokens.rule}`,
      }}
    >
      {items.map((it) => {
        const value = counts[it.flag] ?? 0;
        const meta = FLAG_META[it.flag];
        const bad = value > 0;
        const color = it.severity === "critical" ? tokens.status.critical : tokens.status.warning;
        const body = (
          <div
            style={{ padding: "14px 16px", height: "100%", boxShadow: `inset -1px -1px 0 ${tokens.rule}` }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 6,
                color: tokens.inkSecondary,
                fontSize: 13,
              }}
            >
              {bad ? (
                <ExclamationCircleFilled style={{ color }} />
              ) : (
                <CheckCircleFilled style={{ color: tokens.status.good }} />
              )}
              {meta.label}
              <Tooltip title={meta.hint}>
                <InfoCircleOutlined className="faint" style={{ fontSize: 12 }} />
              </Tooltip>
            </div>
            <div style={{ marginTop: 4 }}>
              <span
                className="num"
                style={{ fontSize: 22, fontWeight: 600, color: bad ? tokens.ink : tokens.inkTertiary }}
              >
                {fmtInt(value)}
              </span>
              <span className="faint" style={{ fontSize: 12, marginLeft: 4 }}>
                个样本
              </span>
            </div>
          </div>
        );
        return bad ? (
          <Link key={it.flag} to={samplesLink(taskId, { flag: it.flag })} style={{ color: "inherit" }}>
            {body}
          </Link>
        ) : (
          <div key={it.flag}>{body}</div>
        );
      })}
    </div>
  );
}

function ProgressPanel({ taskId, active }: { taskId: string; active: boolean }) {
  const { data } = useProgress(taskId, true);
  if (!data) return null;
  const rows = [
    { label: "生成", ...data.generation, current: data.phase === "generate" },
    { label: "评分", ...data.scoring, current: data.phase === "score" },
  ];
  return (
    <div className="panel">
      <h2 className="panel-title">进度</h2>
      <p className="panel-note">
        {active ? "每 3 秒自动刷新。报告在评分完成后生成。" : "任务未完成，下面是中断时的进度。"}
      </p>
      {rows.map((r) => (
        <div
          key={r.label}
          style={{
            display: "grid",
            gridTemplateColumns: "48px 1fr 140px",
            alignItems: "center",
            gap: 12,
            marginBottom: 8,
          }}
        >
          <span style={{ fontWeight: r.current ? 600 : 400 }}>{r.label}</span>
          <Progress
            percent={r.total ? Math.floor((r.done / r.total) * 100) : 0}
            showInfo={false}
            status={r.current && active ? "active" : "normal"}
          />
          <span className="num muted">
            {fmtInt(r.done)} / {fmtInt(r.total)}
          </span>
        </div>
      ))}
    </div>
  );
}

function CancelButton({ taskId }: { taskId: string }) {
  const { modal, message } = App.useApp();
  const cancel = useCancelTask();
  return (
    <Button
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
              .mutateAsync(taskId)
              .then(() => message.success("任务已取消"))
              .catch((e) => message.error(e instanceof ApiError ? e.message : "操作失败，请重试")),
        })
      }
    >
      取消任务
    </Button>
  );
}

export default function TaskReportPage() {
  const { taskId = "" } = useParams();
  const navigate = useNavigate();
  const task = useTask(taskId);
  const done = task.data?.status === "done";
  const report = useReport(taskId, done);
  const [histView, setHistView] = useState<"chart" | "table">("chart");
  const [sp, setSp] = useSearchParams();

  if (task.isLoading)
    return (
      <div className="page">
        <Skeleton active />
      </div>
    );
  if (task.error || !task.data) {
    return (
      <div className="page">
        <Alert
          type="error"
          showIcon
          title={task.error instanceof ApiError ? task.error.message : "任务加载失败"}
        />
      </div>
    );
  }
  const t = task.data;
  const r = report.data;
  const m = r?.metrics;
  const graderById = Object.fromEntries(t.graders.map((g) => [g.id, g]));

  const pickBin = (b: Bin) =>
    navigate(
      samplesLink(taskId, {
        min: String(b.lo),
        // 区间左闭右开，最后一格包含 1.0
        max: String(b.hi >= 1 ? 1 : +(b.hi - 0.000001).toFixed(6)),
      }),
    );

  return (
    <div className="page">
      <Breadcrumb
        items={[{ title: <Link to="/tasks">评测任务</Link> }, { title: t.name || shortId(t.id) }]}
        style={{ marginBottom: 12 }}
      />

      <header
        style={{ display: "flex", alignItems: "flex-start", gap: 16, flexWrap: "wrap", marginBottom: 20 }}
      >
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <h1 className="page-title">{t.name || `任务 ${shortId(t.id)}`}</h1>
            <StatusBadge status={t.status} />
          </div>
          <div
            className="muted"
            style={{ marginTop: 6, display: "flex", gap: "4px 20px", flexWrap: "wrap", fontSize: 13 }}
          >
            <span>模型 {t.model ?? "—"}</span>
            <span>数据集 v{t.dataset_version ?? "?"}</span>
            <span>
              {tierLabel(t.tier)}
              {t.n_runs > 1 ? `，每个样本跑 ${t.n_runs} 次` : ""}
            </span>
            {r?.snapshot.judge_endpoint && <span>评委 {r.snapshot.judge_endpoint.model}</span>}
            <span className="num">创建于 {fmtTime(t.created_at)}</span>
            {t.generation_source_id && (
              <span>
                重评分自{" "}
                <Link to={`/tasks/${t.generation_source_id}`}>{shortId(t.generation_source_id)}</Link>
              </span>
            )}
          </div>
        </div>
        {done && (
          <Button type="primary" onClick={() => navigate(`/tasks/${taskId}/samples`)}>
            查看样本
          </Button>
        )}
        {(isActive(t.status) || t.status === "paused") && <CancelButton taskId={taskId} />}
      </header>

      {(t.status === "failed" || t.status === "paused") && t.error && (
        <Alert
          type={t.status === "failed" ? "error" : "warning"}
          showIcon
          title={t.error}
          style={{ marginBottom: 16 }}
        />
      )}

      {t.gate_baseline_id && (
        <div style={{ marginBottom: 16 }}>
          <TaskGatePanel task={t} />
        </div>
      )}

      {!done && <ProgressPanel taskId={taskId} active={isActive(t.status)} />}

      {done && report.isLoading && <Skeleton active />}
      {done && r && m && (
        <div style={{ display: "grid", gap: 16 }}>
          {r.holdout && (
            <Alert
              type="info"
              showIcon
              title="这是 hold-out 数据集：只显示分数，样本内容与模型输出不对外展示。"
            />
          )}

          <section className="panel" aria-labelledby="overall-h">
            <h2 id="overall-h" className="panel-title">
              总分
            </h2>
            <p className="panel-note">
              规则否决和推理失败记 0 分，质量分按评分器权重加权；浅色带是 bootstrap 95% 置信区间。
            </p>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "16px 40px", alignItems: "center" }}>
              <div>
                <div
                  className="num"
                  style={{ fontSize: 44, fontWeight: 600, lineHeight: 1.05, letterSpacing: "-0.01em" }}
                >
                  {fmtScore(m.overall.mean)}
                </div>
                <div className="num muted" style={{ marginTop: 6 }}>
                  [{fmtScore(m.overall.ci_low)}, {fmtScore(m.overall.ci_high)}]
                </div>
                <div className="faint" style={{ fontSize: 13 }}>
                  {fmtInt(m.overall.n)} 个样本
                </div>
              </div>
              <div style={{ flex: "1 1 320px", minWidth: 0 }}>
                <ScoreRange
                  size="lg"
                  mean={m.overall.mean}
                  low={m.overall.ci_low}
                  high={m.overall.ci_high}
                  n={m.overall.n}
                />
              </div>
            </div>
          </section>

          <section className="panel" style={{ padding: 0, overflow: "hidden" }} aria-labelledby="quality-h">
            <div style={{ padding: "16px 24px 12px" }}>
              <h2 id="quality-h" className="panel-title">
                数据质量
              </h2>
              <p className="panel-note" style={{ marginBottom: 0 }}>
                每项是涉及的样本数，非零项可以点进去逐条查看。
              </p>
            </div>
            <QualityStrip report={r} taskId={taskId} />
          </section>

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(min(420px, 100%), 1fr))",
              gap: 16,
            }}
          >
            <section className="panel" aria-labelledby="graders-h">
              <h2 id="graders-h" className="panel-title">
                各评分器
              </h2>
              <p className="panel-note">每行是该评分器在全部样本上的均值与 95% 置信区间。</p>
              <div style={{ display: "grid", gap: 14 }}>
                {Object.entries(m.by_grader).map(([gid, ci]) => {
                  const g = graderById[gid];
                  return (
                    <div key={gid}>
                      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 2 }}>
                        <Link
                          to={samplesLink(taskId, { grader: gid })}
                          style={{ fontWeight: 500, color: tokens.ink }}
                        >
                          {g?.name ?? shortId(gid)}
                        </Link>
                        {g && <Tag style={{ marginInlineEnd: 0 }}>{graderTypeLabel[g.type] ?? g.type}</Tag>}
                        {g && (
                          <span className="faint num" style={{ fontSize: 12 }}>
                            v{g.version}
                          </span>
                        )}
                        {g && g.type !== "rule" && (
                          <span className="faint num" style={{ fontSize: 12, marginLeft: "auto" }}>
                            权重 {g.weight}
                          </span>
                        )}
                      </div>
                      <ScoreRange
                        size="md"
                        mean={ci.mean}
                        low={ci.ci_low}
                        high={ci.ci_high}
                        n={ci.n}
                        label={g?.name}
                      />
                    </div>
                  );
                })}
              </div>
            </section>

            <section className="panel" aria-labelledby="hist-h">
              <div style={{ display: "flex", alignItems: "flex-start", gap: 12 }}>
                <div style={{ flex: 1 }}>
                  <h2 id="hist-h" className="panel-title">
                    样本总分分布
                  </h2>
                  <p className="panel-note">点击柱子查看该分数段的样本。</p>
                </div>
                <Segmented
                  size="small"
                  value={histView}
                  onChange={(v) => setHistView(v as "chart" | "table")}
                  options={[
                    { label: "图", value: "chart" },
                    { label: "表", value: "table" },
                  ]}
                />
              </div>
              {r.histogram &&
                (histView === "chart" ? (
                  <ScoreHistogram bins={r.histogram} onPick={pickBin} />
                ) : (
                  <ScoreHistogramTable bins={r.histogram} onPick={pickBin} />
                ))}
            </section>
          </div>

          <TaskSlicesPanel
            taskId={taskId}
            tag={sp.get("tag") ?? undefined}
            onTagChange={(tag) => setSp({ tag }, { replace: true })}
          />

          <section className="panel" aria-labelledby="cost-h">
            <h2 id="cost-h" className="panel-title">
              成本
            </h2>
            <div className="num" style={{ display: "flex", gap: 40, flexWrap: "wrap", marginTop: 8 }}>
              <div>
                <div className="faint" style={{ fontSize: 13 }}>
                  已用 token
                </div>
                <div style={{ fontSize: 18, fontWeight: 600 }}>
                  {fmtInt(m.cost_stats?.tokens_used as number | undefined)}
                </div>
              </div>
              <div>
                <div className="faint" style={{ fontSize: 13 }}>
                  预算
                </div>
                <div style={{ fontSize: 18, fontWeight: 600 }}>
                  {r.snapshot.budget_tokens ? fmtInt(r.snapshot.budget_tokens) : "不限"}
                </div>
              </div>
              <div>
                <div className="faint" style={{ fontSize: 13 }}>
                  模型调用
                </div>
                <div style={{ fontSize: 18, fontWeight: 600 }}>
                  {fmtInt(m.cost_stats?.generation_total as number | undefined)}
                </div>
              </div>
              <div>
                <div className="faint" style={{ fontSize: 13 }}>
                  报告生成于
                </div>
                <div style={{ fontSize: 18, fontWeight: 600 }}>{fmtTime(r.generated_at)}</div>
              </div>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
