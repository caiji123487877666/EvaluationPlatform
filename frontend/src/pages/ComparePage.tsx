import { PushpinFilled } from "@ant-design/icons";
import { Alert, Breadcrumb, Button, Empty, Segmented, Select, Skeleton, Space, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { errorText } from "../api/client";
import {
  useCompare,
  useCompareSamples,
  type CompareEntry,
  type CompareSample,
  type DiffDirection,
} from "../api/hooks";
import { CompareSlicesPanel } from "../components/SlicesPanel";
import { DiffRange, diffDomain, VerdictBadge } from "../components/DiffRange";
import { ScoreBar, ScoreRange } from "../components/ScoreRange";
import { TaskPicker } from "../components/TaskPicker";
import { fmtDelta, fmtInt, MAX_COMPARE, sampleLink, shortId, taskName, tierLabel } from "../format";

const TOP = 20;
const DIRECTIONS: DiffDirection[] = ["any", "worse", "better"];
const name = (e: CompareEntry) => taskName({ id: e.task_id, name: e.name });

export default function ComparePage() {
  const navigate = useNavigate();
  const [sp, setSp] = useSearchParams();
  const ids = [...new Set((sp.get("tasks") ?? "").split(",").filter(Boolean))];
  const direction = DIRECTIONS.find((d) => d === sp.get("dir")) ?? "any";
  const focusParam = sp.get("focus") ?? undefined;
  const focus = focusParam && ids.slice(1).includes(focusParam) ? focusParam : undefined;
  const vsParam = sp.get("vs") ?? undefined;
  const vs = vsParam && ids.slice(1).includes(vsParam) ? vsParam : undefined;
  const tag = sp.get("tag") ?? undefined;

  const update = (patch: Record<string, string | undefined>) => {
    const next = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(patch)) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    setSp(next, { replace: true });
  };
  const setIds = (next: string[]) => update({ tasks: next.join(",") });

  const { data, isLoading, error } = useCompare(ids);
  const ready = !!data && data.paired_samples > 0;
  const samples = useCompareSamples(ids, { focus, direction, limit: TOP }, ready);

  const crumbs = (
    <Breadcrumb
      style={{ marginBottom: 12 }}
      items={[{ title: <Link to="/tasks">评测任务</Link> }, { title: "对比" }]}
    />
  );

  if (ids.length < 2 || error) {
    return (
      <div className="page">
        {crumbs}
        <h1 className="page-title" style={{ marginBottom: 16 }}>
          任务对比
        </h1>
        {error ? (
          <Alert
            type="error"
            showIcon
            title={errorText(error, "对比加载失败")}
            action={<Button onClick={() => navigate("/tasks?status=done")}>重新选择</Button>}
          />
        ) : (
          <div className="panel">
            <Empty description="在任务列表勾选至少 2 个同数据集版本的已完成任务">
              <Button type="primary" onClick={() => navigate("/tasks?status=done")}>
                去选任务
              </Button>
            </Empty>
          </div>
        )}
      </div>
    );
  }
  if (isLoading || !data) {
    return (
      <div className="page">
        {crumbs}
        <Skeleton active />
      </div>
    );
  }

  const series = data.series;
  const anchor = series[0];
  const domain = diffDomain(series.flatMap((e) => (e.vs_anchor ? [e.vs_anchor] : [])));
  const dropped = series.filter((e) => e.scored_samples > data.paired_samples);

  const columns: ColumnsType<CompareEntry> = [
    {
      title: "任务",
      key: "task",
      width: 260,
      render: (_, e) => (
        <div>
          <Link to={`/tasks/${e.task_id}`} style={{ fontWeight: 600 }}>
            {name(e)}
          </Link>
          {e.task_id === anchor.task_id && (
            <span className="muted" style={{ marginLeft: 8, whiteSpace: "nowrap" }}>
              <PushpinFilled /> 锚点
            </span>
          )}
          <div className="faint" style={{ fontSize: 12, marginTop: 2 }}>
            <span className="num">{shortId(e.task_id)}</span>
            <span style={{ marginLeft: 12 }}>{e.model ?? "—"}</span>
            <span style={{ marginLeft: 12 }}>
              {tierLabel(e.tier)}
              {e.n_runs > 1 && ` ×${e.n_runs}`}
            </span>
          </div>
        </div>
      ),
    },
    {
      title: "总分（95% 置信区间）",
      key: "score",
      width: 330,
      render: (_, e) =>
        e.n > 0 ? (
          <ScoreRange size="md" mean={e.mean} low={e.ci_low} high={e.ci_high} n={e.n} label={name(e)} />
        ) : (
          <span className="faint">—</span>
        ),
    },
    {
      title: "与锚点的配对差值（95% 置信区间）",
      key: "diff",
      width: 350,
      render: (_, e) =>
        e.vs_anchor ? (
          <DiffRange diff={e.vs_anchor} domain={domain} label={name(e)} />
        ) : (
          <span className="faint">—</span>
        ),
    },
    {
      title: "结论",
      key: "verdict",
      width: 120,
      render: (_, e) => e.vs_anchor && <VerdictBadge verdict={e.vs_anchor.verdict} />,
    },
    {
      title: "",
      key: "actions",
      width: 150,
      render: (_, e) => (
        <Space size={4}>
          {e.task_id !== anchor.task_id && (
            <Button
              size="small"
              type="text"
              onClick={() => setIds([e.task_id, ...ids.filter((i) => i !== e.task_id)])}
            >
              设为锚点
            </Button>
          )}
          {ids.length > 2 && (
            <Button size="small" type="text" onClick={() => setIds(ids.filter((i) => i !== e.task_id))}>
              移除
            </Button>
          )}
        </Space>
      ),
    },
  ];

  const byId = Object.fromEntries(series.map((e) => [e.task_id, e]));
  const sampleCols: ColumnsType<CompareSample> = [
    {
      title: "输入",
      key: "preview",
      render: (_, s) =>
        data.holdout ? (
          <span className="faint num">hold-out，不展示（{shortId(s.sample_id)}）</span>
        ) : (
          <span className="muted">{s.preview}</span>
        ),
    },
    ...series.map((e, i) => ({
      title: (
        <span title={name(e)}>
          {i === 0 && <PushpinFilled aria-label="锚点" />} {name(e)}
        </span>
      ),
      key: e.task_id,
      width: 140,
      ellipsis: true,
      render: (_: unknown, s: CompareSample) => (
        <Link
          to={sampleLink(e.task_id, s.sample_id)}
          onClick={(ev) => ev.stopPropagation()}
          style={{ color: "inherit" }}
          title={`查看该样本在「${name(e)}」里的输出`}
        >
          <ScoreBar score={s.scores[e.task_id]} />
        </Link>
      ),
    })),
    {
      title: "最大差距",
      key: "delta",
      width: 170,
      render: (_, s) => (
        <div>
          <span className="num" style={{ fontWeight: 600 }}>
            {fmtDelta(s.delta, 2)}
          </span>
          {series.length > 2 && (
            <div
              className="faint"
              style={{ fontSize: 12, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
            >
              {byId[s.delta_task_id] ? name(byId[s.delta_task_id]) : shortId(s.delta_task_id)}
            </div>
          )}
        </div>
      ),
    },
  ];

  return (
    <div className="page">
      {crumbs}
      <div style={{ display: "flex", alignItems: "center", gap: 16, flexWrap: "wrap", marginBottom: 16 }}>
        <div style={{ flex: 1, minWidth: 260 }}>
          <h1 className="page-title">任务对比</h1>
          <div className="muted num" style={{ fontSize: 13, marginTop: 6 }}>
            数据集 v{data.dataset_version ?? "?"}，{fmtInt(data.paired_samples)} 个共同样本
          </div>
        </div>
        {ids.length < MAX_COMPARE && (
          <TaskPicker
            style={{ width: 280 }}
            placeholder="添加同数据集版本的任务"
            value={null}
            datasetVersionId={data.dataset_version_id}
            exclude={ids}
            onChange={(id) => id && setIds([...ids, id])}
          />
        )}
      </div>

      <div style={{ display: "grid", gap: 16, gridTemplateColumns: "minmax(0, 1fr)" }}>
        {!ready && (
          <Alert type="warning" showIcon title="这些任务没有共同的有分数样本，无法对比。换一组任务试试。" />
        )}
        {ready && data.paired_samples < 30 && (
          <Alert
            type="warning"
            showIcon
            title={`共同样本只有 ${data.paired_samples} 个，置信区间不太可靠，结论仅供参考。`}
          />
        )}
        {ready && dropped.length > 0 && (
          <Alert
            type="info"
            showIcon
            title={`只用共同样本计算，所以总分可能与单任务报告不同：${dropped
              .map((e) => `${name(e)} 有 ${fmtInt(e.scored_samples - data.paired_samples)} 个样本未参与`)
              .join("；")}。`}
          />
        )}

        <section className="panel" aria-labelledby="series-h">
          <h2 id="series-h" className="panel-title">
            总分与差值
          </h2>
          <p className="panel-note">
            差值 = 该任务 − 锚点，逐样本配对后做 bootstrap。区间不包含 0 才算显著。
            {series.length > 2 && "同时比较多个任务时，偶然出现「显著」的机会也会变大。"}
          </p>
          <Table<CompareEntry>
            rowKey="task_id"
            columns={columns}
            dataSource={series}
            pagination={false}
            scroll={{ x: 1180 }}
          />
        </section>

        {ready && (
          <CompareSlicesPanel
            taskIds={ids}
            names={Object.fromEntries(series.map((e) => [e.task_id, name(e)]))}
            tag={tag}
            vs={vs}
            onChange={update}
          />
        )}

        {ready && (
          <section className="panel" aria-labelledby="samples-h">
            <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "flex-start" }}>
              <div style={{ flex: 1, minWidth: 240 }}>
                <h2 id="samples-h" className="panel-title">
                  差距最大的样本
                </h2>
                <p className="panel-note">
                  {samples.data &&
                    `共 ${fmtInt(samples.data.total)} 个样本有差距${samples.data.total > TOP ? `，显示前 ${TOP} 个` : ""}。`}
                  点击行查看差距最大的那个任务的输出，点击分数查看对应任务的输出。
                </p>
              </div>
              {series.length > 2 && (
                <Select
                  size="small"
                  style={{ width: 200 }}
                  aria-label="只看某个任务"
                  value={focus ?? ""}
                  onChange={(v) => update({ focus: v || undefined })}
                  options={[
                    { value: "", label: "所有任务" },
                    ...series.slice(1).map((e) => ({ value: e.task_id, label: name(e) })),
                  ]}
                />
              )}
              <Segmented
                size="small"
                value={direction}
                onChange={(v) => update({ dir: v === "any" ? undefined : String(v) })}
                options={[
                  { label: "全部", value: "any" },
                  { label: "比锚点差", value: "worse" },
                  { label: "比锚点好", value: "better" },
                ]}
              />
            </div>
            <Table<CompareSample>
              rowKey="sample_id"
              size="middle"
              columns={sampleCols}
              dataSource={samples.data?.items ?? []}
              loading={samples.isFetching}
              pagination={false}
              scroll={{ x: 420 + series.length * 140 }}
              rowClassName={() => "clickable-row"}
              onRow={(s) => ({ onClick: () => navigate(sampleLink(s.delta_task_id, s.sample_id)) })}
              locale={{
                emptyText: (
                  <Empty
                    description={
                      samples.error ? errorText(samples.error, "加载失败") : "没有符合条件的差距样本"
                    }
                  />
                ),
              }}
            />
          </section>
        )}
      </div>
    </div>
  );
}
