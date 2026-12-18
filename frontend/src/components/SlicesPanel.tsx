import { Empty, Select, Table, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { useNavigate } from "react-router-dom";
import { errorText } from "../api/client";
import {
  useCompareSlices,
  useTaskSlices,
  type CompareSlice,
  type SliceView,
  type TagKey,
} from "../api/hooks";
import { fmtInt } from "../format";
import { DiffRange, diffDomain, VerdictBadge } from "./DiffRange";
import { ScoreRange } from "./ScoreRange";

/** 样本少于这个数时提示区间偏宽 */
const FEW = 30;

export const sliceLabel = (v: string | null | undefined) =>
  v === null || v === undefined ? "（未标注）" : v;

export function tagSamplesLink(taskId: string, tag: string, value: string | null) {
  const q = new URLSearchParams({ tag, tag_value: value ?? "" });
  return `/tasks/${taskId}/samples?${q.toString()}`;
}

function TagSelect({
  tags,
  value,
  onChange,
}: {
  tags: TagKey[];
  value?: string | null;
  onChange: (tag: string) => void;
}) {
  return (
    <Select
      size="small"
      style={{ width: 200 }}
      aria-label="按哪个标签分组"
      value={value ?? undefined}
      onChange={onChange}
      options={tags.map((t) => ({
        value: t.key,
        label: `${t.key}（${t.n_values} 种，${fmtInt(t.tagged_samples)} 个样本）`,
      }))}
    />
  );
}

function SampleCount({ n }: { n: number }) {
  return n < FEW ? (
    <Tooltip title={`只有 ${n} 个样本，置信区间较宽，结论仅供参考`}>
      <span className="num" style={{ textDecoration: "underline dotted" }}>
        {fmtInt(n)}
      </span>
    </Tooltip>
  ) : (
    <span className="num">{fmtInt(n)}</span>
  );
}

function Note({ omitted }: { omitted: number }) {
  return (
    <p className="panel-note">
      每组单独做 bootstrap，组越小区间越宽；带虚线下划线的样本数少于 {FEW}。
      {omitted > 0 && `取值太多，只显示样本最多的 50 组，另有 ${omitted} 组未显示。`}
      列表型标签的每个值各算一组，同一个样本可能出现在多组里。
    </p>
  );
}

/** 报告页：按标签看总分 */
export function TaskSlicesPanel({
  taskId,
  tag,
  onTagChange,
}: {
  taskId: string;
  tag?: string;
  onTagChange: (tag: string) => void;
}) {
  const navigate = useNavigate();
  const { data, isLoading, error } = useTaskSlices(taskId, tag);
  if (!isLoading && !error && data && data.tags.length === 0) return null; // 数据集没有标签，不占位置
  const key = data?.tag;

  const columns: ColumnsType<SliceView> = [
    { title: key ?? "标签", key: "v", render: (_, s) => <span>{sliceLabel(s.value)}</span> },
    { title: "样本数", key: "n", width: 90, align: "right", render: (_, s) => <SampleCount n={s.n} /> },
    {
      title: "总分（95% 置信区间）",
      key: "score",
      width: 420,
      render: (_, s) => (
        <ScoreRange
          size="md"
          mean={s.mean}
          low={s.ci_low}
          high={s.ci_high}
          n={s.n}
          label={sliceLabel(s.value)}
        />
      ),
    },
  ];

  return (
    <section className="panel" aria-labelledby="slices-h">
      <div style={{ display: "flex", alignItems: "flex-start", gap: 12, flexWrap: "wrap" }}>
        <div style={{ flex: 1, minWidth: 240 }}>
          <h2 id="slices-h" className="panel-title">
            按标签
          </h2>
          <Note omitted={data?.omitted_values ?? 0} />
        </div>
        {data && <TagSelect tags={data.tags} value={key} onChange={onTagChange} />}
      </div>
      <Table<SliceView>
        rowKey={(s) => s.value ?? "\u0000"}
        size="middle"
        columns={columns}
        dataSource={data?.slices ?? []}
        loading={isLoading}
        pagination={{ pageSize: 10, hideOnSinglePage: true, showSizeChanger: false }}
        scroll={{ x: 640 }}
        rowClassName={() => "clickable-row"}
        onRow={(s) => ({ onClick: () => key && navigate(tagSamplesLink(taskId, key, s.value)) })}
        locale={{ emptyText: <Empty description={error ? errorText(error, "加载失败") : "没有数据"} /> }}
      />
    </section>
  );
}

/** 对比页：按标签比较某个任务与锚点 */
export function CompareSlicesPanel({
  taskIds,
  names,
  tag,
  vs,
  onChange,
}: {
  taskIds: string[];
  names: Record<string, string>;
  tag?: string;
  vs?: string;
  onChange: (patch: { tag?: string; vs?: string }) => void;
}) {
  const navigate = useNavigate();
  const { data, isLoading, error } = useCompareSlices(taskIds, tag, vs);
  if (!isLoading && !error && data && data.tags.length === 0) return null;
  const key = data?.tag;
  const vsId = data?.vs_task_id;
  const domain = diffDomain((data?.slices ?? []).map((s) => s.diff));

  const columns: ColumnsType<CompareSlice> = [
    { title: key ?? "标签", key: "v", render: (_, s) => sliceLabel(s.value) },
    { title: "样本数", key: "n", width: 80, align: "right", render: (_, s) => <SampleCount n={s.n} /> },
    {
      title: data ? names[data.anchor_task_id] : "锚点",
      key: "a",
      width: 190,
      render: (_, s) => (
        <ScoreRange mean={s.anchor.mean} low={s.anchor.ci_low} high={s.anchor.ci_high} n={s.n} />
      ),
    },
    {
      title: vsId ? names[vsId] : "对比任务",
      key: "o",
      width: 190,
      render: (_, s) => (
        <ScoreRange mean={s.other.mean} low={s.other.ci_low} high={s.other.ci_high} n={s.n} />
      ),
    },
    {
      title: "差值（95% 置信区间）",
      key: "d",
      width: 300,
      render: (_, s) => <DiffRange diff={s.diff} domain={domain} label={sliceLabel(s.value)} />,
    },
    {
      title: "结论",
      key: "verdict",
      width: 120,
      render: (_, s) => <VerdictBadge verdict={s.diff.verdict} />,
    },
  ];

  return (
    <section className="panel" aria-labelledby="cmp-slices-h">
      <div style={{ display: "flex", alignItems: "flex-start", gap: 12, flexWrap: "wrap" }}>
        <div style={{ flex: 1, minWidth: 240 }}>
          <h2 id="cmp-slices-h" className="panel-title">
            按标签对比
          </h2>
          <Note omitted={data?.omitted_values ?? 0} />
        </div>
        {taskIds.length > 2 && (
          <Select
            size="small"
            style={{ width: 200 }}
            aria-label="和锚点比较的任务"
            value={vsId}
            onChange={(v) => onChange({ vs: v })}
            options={taskIds.slice(1).map((id) => ({ value: id, label: names[id] }))}
          />
        )}
        {data && <TagSelect tags={data.tags} value={key} onChange={(t) => onChange({ tag: t })} />}
      </div>
      <Table<CompareSlice>
        rowKey={(s) => s.value ?? "\u0000"}
        size="middle"
        columns={columns}
        dataSource={data?.slices ?? []}
        loading={isLoading}
        pagination={{ pageSize: 10, hideOnSinglePage: true, showSizeChanger: false }}
        scroll={{ x: 1000 }}
        rowClassName={() => "clickable-row"}
        onRow={(s) => ({
          onClick: () => key && vsId && navigate(tagSamplesLink(vsId, key, s.value)),
        })}
        locale={{ emptyText: <Empty description={error ? errorText(error, "加载失败") : "没有数据"} /> }}
      />
    </section>
  );
}
