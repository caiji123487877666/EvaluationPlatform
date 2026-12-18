import { Breadcrumb, Button, Empty, Select, Segmented, Slider, Table, Tag, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { CheckCircleFilled, CloseCircleFilled, CloseOutlined } from "@ant-design/icons";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { ApiError } from "../api/client";
import { useSamples, useTask, type SampleFlag, type SampleRow } from "../api/hooks";
import { FLAG_META, FLAG_ORDER, FlagTag } from "../components/FlagTag";
import { sliceLabel } from "../components/SlicesPanel";
import { ScoreBar } from "../components/ScoreRange";
import { SampleDetailPanel } from "../components/SampleDetailPanel";
import { fmtScore, shortId } from "../format";
import { tokens } from "../theme";

const PAGE = 50;

/** 筛选条件全部放在 URL 里：报告页的链接能直接带条件进来，也方便把一组 badcase 发给同事 */
function useFilters() {
  const [sp, setSp] = useSearchParams();
  const num = (k: string) => (sp.get(k) !== null && sp.get(k) !== "" ? Number(sp.get(k)) : undefined);
  const filters = {
    min: num("min"),
    max: num("max"),
    flags: sp.getAll("flag") as SampleFlag[],
    sort: (sp.get("sort") === "desc" ? "score_desc" : "score_asc") as "score_asc" | "score_desc",
    grader: sp.get("grader") ?? undefined,
    page: num("page") ?? 1,
    open: sp.get("open") ?? undefined,
    // 从「按标签」点进来：tag_value 为空表示没有这个标签的样本
    tag: sp.get("tag") || undefined,
    tagValue: sp.get("tag_value") ?? "",
  };
  const update = (patch: Record<string, string | string[] | undefined>, keepPage = false) => {
    const next = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(patch)) {
      next.delete(k);
      if (Array.isArray(v)) v.forEach((x) => next.append(k, x));
      else if (v !== undefined && v !== "") next.set(k, v);
    }
    if (!keepPage) next.delete("page");
    setSp(next, { replace: true });
  };
  return { filters, update };
}

export default function SamplesPage() {
  const { taskId = "" } = useParams();
  const task = useTask(taskId);
  const { filters, update } = useFilters();
  const { data, isLoading, isFetching, error } = useSamples(taskId, {
    sort: filters.sort,
    min_score: filters.min,
    max_score: filters.max,
    flag: filters.flags.length ? filters.flags : undefined,
    grader_id: filters.grader,
    tag: filters.tag,
    tag_value: filters.tag ? filters.tagValue : undefined,
    offset: (filters.page - 1) * PAGE,
    limit: PAGE,
  });
  const graders = data?.graders ?? task.data?.graders ?? [];
  const filtered =
    filters.min !== undefined || filters.max !== undefined || filters.flags.length > 0 || !!filters.tag;

  const graderCols: ColumnsType<SampleRow> = graders.map((g) => ({
    title: (
      <Tooltip title={`${g.name} v${g.version}`}>
        <span style={{ whiteSpace: "nowrap" }}>{g.name}</span>
      </Tooltip>
    ),
    key: g.id,
    width: 130,
    ellipsis: true,
    render: (_: unknown, row: SampleRow) => {
      const v = row.grader_scores[g.id];
      if (v === undefined) return <span className="faint">—</span>;
      if (g.type === "rule") {
        return v >= 1 ? (
          <span style={{ color: tokens.status.goodText }}>
            <CheckCircleFilled style={{ color: tokens.status.good }} /> 通过
          </span>
        ) : v <= 0 ? (
          <span style={{ color: tokens.status.criticalText }}>
            <CloseCircleFilled style={{ color: tokens.status.critical }} /> 否决
          </span>
        ) : (
          <span className="num">{Math.round(v * 100)}% 通过</span>
        );
      }
      return <span className="num">{fmtScore(v, 2)}</span>;
    },
  }));

  const columns: ColumnsType<SampleRow> = [
    {
      title: filters.grader ? "该评分器" : "总分",
      key: "score",
      width: 120,
      render: (_, row) => <ScoreBar score={filters.grader ? row.grader_scores[filters.grader] : row.score} />,
    },
    ...graderCols,
    {
      title: "标记",
      key: "flags",
      width: 240,
      render: (_, row) => (row.flags.length ? row.flags.map((f) => <FlagTag key={f} flag={f} />) : null),
    },
    {
      title: "输入",
      key: "preview",
      render: (_, row) =>
        data?.holdout ? (
          <span className="faint">hold-out，不展示</span>
        ) : (
          <span
            className="muted"
            style={{
              display: "-webkit-box",
              WebkitLineClamp: 2,
              WebkitBoxOrient: "vertical",
              overflow: "hidden",
            }}
          >
            {row.preview}
          </span>
        ),
    },
  ];

  const range: [number, number] = [filters.min ?? 0, filters.max ?? 1];
  const t = task.data;
  const pinned =
    filters.open && data && !data.items.some((i) => i.sample_id === filters.open) ? filters.open : undefined;

  return (
    <div className="page">
      <Breadcrumb
        style={{ marginBottom: 12 }}
        items={[
          { title: <Link to="/tasks">评测任务</Link> },
          { title: <Link to={`/tasks/${taskId}`}>{t?.name || shortId(taskId)}</Link> },
          { title: "样本" },
        ]}
      />
      <div style={{ display: "flex", alignItems: "baseline", gap: 12, marginBottom: 16, flexWrap: "wrap" }}>
        <h1 className="page-title">样本</h1>
        {data && (
          <span className="muted num">{filtered ? `筛出 ${data.total} 个` : `共 ${data.total} 个`}</span>
        )}
      </div>

      {/* 筛选：一行放下，所有条件同步到 URL */}
      <div
        className="panel"
        style={{
          display: "flex",
          gap: 24,
          alignItems: "center",
          flexWrap: "wrap",
          padding: "14px 20px",
          marginBottom: 12,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span className="muted" style={{ fontSize: 13 }}>
            分数
          </span>
          <Slider
            range
            min={0}
            max={1}
            step={0.05}
            value={range}
            style={{ width: 160, margin: "0 6px" }}
            tooltip={{ formatter: (v) => (v ?? 0).toFixed(2) }}
            onChangeComplete={(v) => {
              const [lo, hi] = v as number[];
              update({ min: lo > 0 ? String(lo) : undefined, max: hi < 1 ? String(hi) : undefined });
            }}
          />
          <span className="num faint" style={{ fontSize: 12, minWidth: 72 }}>
            {range[0].toFixed(2)}–{range[1].toFixed(2)}
          </span>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
          <span className="muted" style={{ fontSize: 13, marginRight: 4 }}>
            标记
          </span>
          {FLAG_ORDER.map((f) => {
            const count = data?.flag_counts?.[f] ?? 0;
            const on = filters.flags.includes(f);
            return (
              <Button
                key={f}
                size="small"
                type={on ? "primary" : "default"}
                ghost={on}
                disabled={!on && count === 0}
                aria-pressed={on}
                title={FLAG_META[f].hint}
                onClick={() =>
                  update({ flag: on ? filters.flags.filter((x) => x !== f) : [...filters.flags, f] })
                }
              >
                {FLAG_META[f].label}{" "}
                <span className="num" style={{ marginLeft: 4 }}>
                  {count}
                </span>
              </Button>
            );
          })}
        </div>
        {filters.tag && (
          <Tag
            closable
            onClose={() => update({ tag: undefined, tag_value: undefined })}
            closeIcon={<CloseOutlined aria-label="去掉标签筛选" />}
            style={{ marginInlineEnd: 0 }}
          >
            {filters.tag} = {sliceLabel(filters.tagValue || null)}
          </Tag>
        )}
        <div style={{ display: "flex", alignItems: "center", gap: 8, marginLeft: "auto", flexWrap: "wrap" }}>
          <Select
            size="small"
            style={{ width: 150 }}
            value={filters.grader ?? ""}
            onChange={(v) => update({ grader: v || undefined })}
            options={[
              { label: "按总分", value: "" },
              ...graders.map((g) => ({ label: `按 ${g.name}`, value: g.id })),
            ]}
            aria-label="排序依据"
          />
          <Segmented
            size="small"
            value={filters.sort}
            onChange={(v) => update({ sort: v === "score_desc" ? "desc" : undefined })}
            options={[
              { label: "低分在前", value: "score_asc" },
              { label: "高分在前", value: "score_desc" },
            ]}
          />
          {filtered && (
            <Button
              size="small"
              type="link"
              onClick={() =>
                update({
                  min: undefined,
                  max: undefined,
                  flag: undefined,
                  tag: undefined,
                  tag_value: undefined,
                })
              }
            >
              清除筛选
            </Button>
          )}
        </div>
      </div>

      {/* 从对比页、门禁结果跳进来的样本不一定在当前页，单独置顶展示 */}
      {pinned && (
        <section className="panel" style={{ marginBottom: 12 }} aria-label="指定样本">
          <div style={{ display: "flex", alignItems: "center", marginBottom: 8 }}>
            <h2 className="panel-title num">样本 {shortId(pinned)}</h2>
            <Button
              size="small"
              style={{ marginLeft: "auto" }}
              onClick={() => update({ open: undefined }, true)}
            >
              收起
            </Button>
          </div>
          <SampleDetailPanel taskId={taskId} sampleId={pinned} />
        </section>
      )}

      <div className="panel" style={{ padding: 0, overflow: "hidden" }}>
        <Table<SampleRow>
          rowKey="sample_id"
          size="middle"
          columns={columns}
          dataSource={data?.items ?? []}
          loading={isLoading || isFetching}
          scroll={{ x: 900 }}
          expandable={{
            expandRowByClick: true,
            expandedRowKeys: filters.open ? [filters.open] : [],
            onExpand: (expanded, row) => update({ open: expanded ? row.sample_id : undefined }, true),
            expandedRowRender: (row) => <SampleDetailPanel taskId={taskId} sampleId={row.sample_id} />,
          }}
          rowClassName={() => "clickable-row"}
          pagination={{
            current: filters.page,
            pageSize: PAGE,
            total: data?.total ?? 0,
            showSizeChanger: false,
            hideOnSinglePage: true,
            onChange: (p) => update({ page: p > 1 ? String(p) : undefined, open: undefined }, true),
          }}
          locale={{
            emptyText: error ? (
              <Empty description={error instanceof ApiError ? error.message : "加载失败"} />
            ) : (
              <Empty description={filtered ? "没有符合条件的样本，放宽筛选试试" : "这个任务还没有评分结果"} />
            ),
          }}
        />
      </div>
    </div>
  );
}
