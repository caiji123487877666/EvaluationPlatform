import { CheckCircleFilled, CloseCircleFilled, WarningFilled } from "@ant-design/icons";
import { Alert, Skeleton, Tabs, Tag } from "antd";
import { ApiError } from "../api/client";
import { useSample, type SampleDetail } from "../api/hooks";
import { fmtInt, fmtScore, graderTypeLabel } from "../format";
import { tokens } from "../theme";

type Grade = SampleDetail["runs"][number]["results"][number];

function show(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  return JSON.stringify(value, null, 2);
}

/** 输入：问答题直接显示问题，多轮对话逐条显示，其他结构原样显示 JSON */
function InputView({ input }: { input: Record<string, unknown> }) {
  const messages = input.messages as { role: string; content: unknown }[] | undefined;
  if (Array.isArray(messages)) {
    return (
      <div style={{ display: "grid", gap: 8 }}>
        {messages.map((msg, i) => (
          <div key={i}>
            <div className="faint" style={{ fontSize: 12, marginBottom: 2 }}>
              {msg.role}
            </div>
            <pre className="textblock">{show(msg.content)}</pre>
          </div>
        ))}
      </div>
    );
  }
  const keys = Object.keys(input);
  if (keys.length === 1 && typeof input[keys[0]] === "string") {
    return <pre className="textblock">{input[keys[0]] as string}</pre>;
  }
  return <pre className="textblock">{show(input)}</pre>;
}

/** 评分理由：不同评分器 detail 结构不同，挑出对人有用的部分 */
function reasonOf(g: Grade): string | null {
  const d = g.detail ?? {};
  if (g.error) return g.error;
  if (typeof d.reason === "string" && d.reason) return d.reason;
  if (Array.isArray(d.failures) && d.failures.length) return (d.failures as string[]).join("\n");
  if (typeof d.similarity === "number") return `与参考答案的文本相似度 ${fmtScore(d.similarity as number)}`;
  return null;
}

function GradeLine({ g }: { g: Grade }) {
  const reason = reasonOf(g);
  const isRule = g.grader_type === "rule";
  let verdict;
  if (g.error) {
    verdict = (
      <span style={{ color: tokens.status.warningText }}>
        <WarningFilled style={{ color: tokens.status.warning }} /> 出错，不计分
      </span>
    );
  } else if (isRule) {
    verdict = g.passed ? (
      <span style={{ color: tokens.status.goodText }}>
        <CheckCircleFilled style={{ color: tokens.status.good }} /> 通过
      </span>
    ) : (
      <span style={{ color: tokens.status.criticalText }}>
        <CloseCircleFilled style={{ color: tokens.status.critical }} /> 否决
      </span>
    );
  } else {
    const raw = g.detail?.raw_score as number | undefined;
    const max = g.detail?.max_score as number | undefined;
    verdict = (
      <span className="num" style={{ fontWeight: 600 }}>
        {fmtScore(g.score, 2)}
        {raw !== undefined && max !== undefined && (
          <span className="faint" style={{ fontWeight: 400 }}>
            （{raw} / {max}）
          </span>
        )}
      </span>
    );
  }
  return (
    <div style={{ padding: "10px 0", borderTop: `1px solid ${tokens.rule}` }}>
      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <span style={{ fontWeight: 500 }}>{g.grader_name}</span>
        <Tag style={{ marginInlineEnd: 0 }}>{graderTypeLabel[g.grader_type] ?? g.grader_type}</Tag>
        <span className="faint num" style={{ fontSize: 12 }}>
          v{g.grader_version}
        </span>
        <span style={{ marginLeft: "auto" }}>{verdict}</span>
      </div>
      {reason && (
        <div className="muted" style={{ fontSize: 13, marginTop: 4, whiteSpace: "pre-wrap" }}>
          {reason}
        </div>
      )}
    </div>
  );
}

export function SampleDetailPanel({ taskId, sampleId }: { taskId: string; sampleId: string }) {
  const { data, isLoading, error } = useSample(taskId, sampleId);
  if (isLoading) return <Skeleton active paragraph={{ rows: 4 }} />;
  if (error || !data) {
    return <Alert type="error" showIcon title={error instanceof ApiError ? error.message : "样本加载失败"} />;
  }

  const runs = data.runs.map((run) => ({
    key: String(run.run_index),
    label: (
      <span>
        第 {run.run_index + 1} 次
        {run.generation_error ||
        run.results.some((g) => g.grader_type === "rule" && !g.error && !g.passed) ? (
          <CloseCircleFilled
            style={{ color: tokens.status.critical, marginLeft: 6 }}
            aria-label="推理失败或规则否决"
          />
        ) : run.results.some((g) => g.error) ? (
          <WarningFilled style={{ color: tokens.status.warning, marginLeft: 6 }} aria-label="评分器出错" />
        ) : null}
      </span>
    ),
    children: (
      <div>
        {run.generation_error ? (
          <Alert type="error" showIcon title="这次推理失败，按 0 分计" description={run.generation_error} />
        ) : data.holdout ? (
          <p className="muted">hold-out 数据集不展示模型输出。</p>
        ) : (
          <>
            <div className="faint" style={{ fontSize: 12, marginBottom: 4 }}>
              模型输出
            </div>
            <pre className="textblock">{run.output ?? "（输出文件缺失）"}</pre>
          </>
        )}
        <div
          className="faint num"
          style={{ fontSize: 12, margin: "6px 0 4px", display: "flex", gap: 16, flexWrap: "wrap" }}
        >
          <span>{fmtInt(run.tokens_used)} tokens</span>
          <span>{fmtInt(Math.round(run.latency_ms))} ms</span>
          {run.served_model_version && <span>服务端模型 {run.served_model_version}</span>}
          {run.system_fingerprint && <span>指纹 {run.system_fingerprint}</span>}
        </div>
        {run.results.map((g) => (
          <GradeLine key={g.grader_id} g={g} />
        ))}
        {!run.generation_error && run.results.length === 0 && (
          <p className="faint" style={{ marginTop: 8 }}>
            这次没有评分结果。
          </p>
        )}
      </div>
    ),
  }));

  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1.25fr)",
        gap: 24,
        padding: "4px 8px 12px",
      }}
    >
      <div style={{ display: "grid", gap: 12, alignContent: "start" }}>
        {data.holdout ? (
          <p className="muted">hold-out 数据集：只展示分数，不展示输入和参考答案。</p>
        ) : (
          <>
            <div>
              <div className="faint" style={{ fontSize: 12, marginBottom: 4 }}>
                输入
              </div>
              {data.input && <InputView input={data.input} />}
            </div>
            <div>
              <div className="faint" style={{ fontSize: 12, marginBottom: 4 }}>
                参考答案
              </div>
              {data.reference && Object.keys(data.reference).length > 0 ? (
                <InputView input={data.reference} />
              ) : (
                <p className="faint">没有参考答案</p>
              )}
            </div>
          </>
        )}
        {Object.keys(data.tags ?? {}).length > 0 && (
          <div>
            {Object.entries(data.tags).map(([k, v]) => (
              <Tag key={k}>
                {k}: {show(v)}
              </Tag>
            ))}
          </div>
        )}
        <div className="faint num" style={{ fontSize: 12 }}>
          样本 {data.sample_id}
        </div>
      </div>
      <div>
        {runs.length === 1 ? runs[0].children : <Tabs size="small" items={runs} />}
        {runs.length === 0 && <p className="faint">没有生成记录。</p>}
      </div>
    </div>
  );
}
