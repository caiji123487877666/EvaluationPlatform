import { Select } from "antd";
import { useEffect, useState, type CSSProperties } from "react";
import { useDoneTasks, type Task, type TaskBrief } from "../api/hooks";
import { fmtScore, fmtTime, shortId, taskName, tierLabel } from "../format";
import { ScoreRange } from "./ScoreRange";

interface Props {
  id?: string;
  value?: string | null;
  onChange?: (id: string | undefined) => void;
  datasetVersionId?: string;
  tier?: Task["tier"];
  exclude?: string[];
  placeholder?: string;
  style?: CSSProperties;
}

/** 选择一个已完成的任务：远程搜索名称或 ID 前缀 */
export function TaskPicker({
  id,
  value,
  onChange,
  datasetVersionId,
  tier,
  exclude = [],
  placeholder = "搜索任务名称或 ID",
  style,
}: Props) {
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<Task>();
  useEffect(() => {
    const timer = setTimeout(() => setQ(text.trim()), 250);
    return () => clearTimeout(timer);
  }, [text]);
  const { data, isFetching } = useDoneTasks({
    q: q || undefined,
    dataset_version_id: datasetVersionId,
    tier,
  });
  const tasks = (data?.items ?? []).filter((t) => !exclude.includes(t.id));
  // 选中后搜索词会清空、列表换成最近 50 个；已选任务不在其中时补上，否则框里只剩一串 ID
  const options =
    picked && picked.id === value && !tasks.some((t) => t.id === value) ? [picked, ...tasks] : tasks;

  return (
    <Select
      id={id}
      style={{ width: "100%", ...style }}
      value={value}
      allowClear
      showSearch={{ filterOption: false, onSearch: setText }}
      loading={isFetching}
      placeholder={placeholder}
      aria-label={placeholder}
      notFoundContent={isFetching ? "搜索中…" : "没有符合条件的已完成任务"}
      onChange={(v) => {
        setPicked(options.find((t) => t.id === v));
        onChange?.(v ?? undefined);
      }}
      options={options.map((t) => ({ value: t.id, label: taskName(t), task: t }))}
      optionRender={(o) => {
        const t = o.data.task;
        return (
          <div>
            <div>{taskName(t)}</div>
            <div className="faint num" style={{ fontSize: 12 }}>
              {shortId(t.id)} · {t.model ?? "—"} · 数据集 v{t.dataset_version ?? "?"} · {tierLabel(t.tier)} ·{" "}
              {fmtTime(t.created_at)}
              {t.overall && ` · [${fmtScore(t.overall.ci_low)}, ${fmtScore(t.overall.ci_high)}]`}
            </div>
          </div>
        );
      }}
    />
  );
}

/** 任务摘要里的总分区间 */
export function BriefScore({ task, size = "sm" }: { task?: TaskBrief | null; size?: "sm" | "md" }) {
  const o = task?.overall;
  if (!o || o.n === 0) return <span className="faint">没有分数</span>;
  return <ScoreRange size={size} mean={o.mean} low={o.ci_low} high={o.ci_high} n={o.n} />;
}
