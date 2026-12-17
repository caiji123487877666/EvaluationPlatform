export const fmtScore = (v: number | null | undefined, digits = 3) =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : v.toFixed(digits);

/** 差值必须带符号：+0.012 / −0.034（用真正的减号，和加号等宽） */
export const fmtDelta = (v: number, digits = 3) => {
  const s = Math.abs(v).toFixed(digits);
  if (Number(s) === 0) return s;
  return (v > 0 ? "+" : "−") + s;
};

export const fmtInt = (v: number | null | undefined) =>
  v === null || v === undefined ? "—" : v.toLocaleString("zh-CN");

const dtf = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});
export const fmtTime = (iso: string | null | undefined) => (iso ? dtf.format(new Date(iso)) : "—");

export const shortId = (id: string) => id.slice(0, 8);

export const tierLabel = (t: string | null | undefined) =>
  t === "smoke" ? "冒烟" : t === "full" ? "全量" : "—";

export const graderTypeLabel: Record<string, string> = {
  rule: "规则",
  similarity: "相似度",
  judge: "评委模型",
};

export const taskName = (t: { id: string; name: string }) => t.name || `任务 ${shortId(t.id)}`;

export const compareLink = (ids: string[]) => `/compare?tasks=${ids.join(",")}`;
export const sampleLink = (taskId: string, sampleId: string) =>
  `/tasks/${taskId}/samples?open=${encodeURIComponent(sampleId)}`;

/** 一次最多对比的任务数：再多表格放不下，多重比较也更容易误报 */
export const MAX_COMPARE = 6;
