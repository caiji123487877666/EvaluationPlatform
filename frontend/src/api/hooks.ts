import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, unwrap, type Schemas } from "./client";

export type Task = Schemas["TaskView"];
export type TaskStatus = Task["status"];
export type Report = Schemas["ReportView"];
export type Progress = Schemas["ProgressView"];
export type SampleList = Schemas["SampleList"];
export type SampleRow = Schemas["SampleRow"];
export type SampleFlag = SampleRow["flags"][number];
export type SampleDetail = Schemas["SampleDetail"];
export type CI = Schemas["CI"];
export type GraderRef = Schemas["GraderRef"];

export type TaskBrief = Schemas["TaskBrief"];
export type CompareEntry = Schemas["CompareEntry"];
export type CompareSample = Schemas["CompareSample"];
export type Verdict = Schemas["PairedDiff"]["verdict"];
export type Baseline = Schemas["BaselineView"];
export type Proposal = Schemas["Proposal"];
export type ApprovalRecord = Schemas["ApprovalRecord"];
export type GateCheck = Schemas["GateCheck"];
export type TagKey = Schemas["TagKey"];
export type SliceView = Schemas["SliceView"];
export type CompareSlice = Schemas["CompareSlice"];
export type GraderItem = Schemas["GraderItem"];
export type EvalTaskCreate = Schemas["EvalTaskCreate"];

const ACTIVE: TaskStatus[] = ["pending", "running"];
export const isActive = (s: TaskStatus) => ACTIVE.includes(s);

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: () => unwrap(api.GET("/api/v1/auth/me")),
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function useTasks(status: TaskStatus[] | undefined, cursor: string | undefined) {
  return useQuery({
    queryKey: ["tasks", status, cursor],
    queryFn: () =>
      unwrap(api.GET("/api/v1/eval-tasks", { params: { query: { status, cursor, limit: 50 } } })),
    placeholderData: keepPreviousData,
    // 有任务在跑时定时刷新，全部结束后停止轮询
    refetchInterval: (q) => (q.state.data?.items.some((t) => isActive(t.status)) ? 5000 : false),
  });
}

export function useTask(taskId: string) {
  return useQuery({
    queryKey: ["task", taskId],
    queryFn: () => unwrap(api.GET("/api/v1/eval-tasks/{task_id}", { params: { path: { task_id: taskId } } })),
    refetchInterval: (q) => (q.state.data && isActive(q.state.data.status) ? 4000 : false),
  });
}

export function useProgress(taskId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["progress", taskId],
    queryFn: () =>
      unwrap(api.GET("/api/v1/eval-tasks/{task_id}/progress", { params: { path: { task_id: taskId } } })),
    enabled,
    refetchInterval: enabled ? 3000 : false,
  });
}

export function useReport(taskId: string, enabled = true) {
  return useQuery({
    queryKey: ["report", taskId],
    queryFn: () =>
      unwrap(api.GET("/api/v1/eval-tasks/{task_id}/report", { params: { path: { task_id: taskId } } })),
    enabled,
  });
}

export interface SampleQuery {
  sort: "score_asc" | "score_desc";
  min_score?: number;
  max_score?: number;
  flag?: SampleFlag[];
  grader_id?: string;
  tag?: string;
  tag_value?: string;
  offset: number;
  limit: number;
}

export function useSamples(taskId: string, q: SampleQuery) {
  return useQuery({
    queryKey: ["samples", taskId, q],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/eval-tasks/{task_id}/samples", {
          params: { path: { task_id: taskId }, query: q },
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

export function useSample(taskId: string, sampleId: string) {
  return useQuery({
    queryKey: ["sample", taskId, sampleId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/eval-tasks/{task_id}/samples/{sample_id}", {
          params: { path: { task_id: taskId, sample_id: sampleId } },
        }),
      ),
    staleTime: 60_000,
  });
}

function useInvalidateTasks() {
  const qc = useQueryClient();
  return (taskId?: string) => {
    qc.invalidateQueries({ queryKey: ["tasks"] });
    if (taskId) {
      qc.invalidateQueries({ queryKey: ["task", taskId] });
      qc.invalidateQueries({ queryKey: ["progress", taskId] });
    }
  };
}

export function useCancelTask() {
  const invalidate = useInvalidateTasks();
  return useMutation({
    mutationFn: (taskId: string) =>
      unwrap(api.POST("/api/v1/eval-tasks/{task_id}:cancel", { params: { path: { task_id: taskId } } })),
    onSuccess: (t) => invalidate(t.id),
  });
}

export function useResumeTask() {
  const invalidate = useInvalidateTasks();
  return useMutation({
    mutationFn: (v: { taskId: string; newBudget?: number }) =>
      unwrap(
        api.POST("/api/v1/eval-tasks/{task_id}:resume", {
          params: { path: { task_id: v.taskId }, query: { new_budget: v.newBudget } },
        }),
      ),
    onSuccess: (t) => invalidate(t.id),
  });
}

export function useCloneTask() {
  const invalidate = useInvalidateTasks();
  return useMutation({
    mutationFn: (taskId: string) =>
      unwrap(api.POST("/api/v1/eval-tasks/{task_id}:clone", { params: { path: { task_id: taskId } } })),
    onSuccess: () => invalidate(),
  });
}

/** 任务选择器：只列已完成的任务，可限定数据集版本与层级，按名称或 ID 搜索 */
export interface TaskSearch {
  q?: string;
  dataset_version_id?: string;
  tier?: Task["tier"];
}

export function useDoneTasks(search: TaskSearch) {
  return useQuery({
    queryKey: ["tasks", "search", search],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/eval-tasks", { params: { query: { ...search, status: ["done"], limit: 50 } } }),
      ),
    placeholderData: keepPreviousData,
  });
}

// ---------------- 多任务对比 ----------------

export function useCompare(taskIds: string[]) {
  return useQuery({
    queryKey: ["compare", taskIds],
    queryFn: () => unwrap(api.GET("/api/v1/compare", { params: { query: { task_ids: taskIds.join(",") } } })),
    enabled: taskIds.length >= 2,
    staleTime: 60_000,
  });
}

export type DiffDirection = "any" | "worse" | "better";

export function useCompareSamples(
  taskIds: string[],
  q: { focus?: string; direction: DiffDirection; limit: number },
  enabled: boolean,
) {
  return useQuery({
    queryKey: ["compare-samples", taskIds, q],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/compare/samples", { params: { query: { task_ids: taskIds.join(","), ...q } } }),
      ),
    enabled,
    // 只在改筛选时沿用旧数据；换了任务集合，旧行里没有新任务的分数
    placeholderData: (prev, prevQuery) =>
      (prevQuery?.queryKey[1] as string[] | undefined)?.join() === taskIds.join() ? prev : undefined,
  });
}

// ---------------- 基线与审批 ----------------

export function useBaselines() {
  return useQuery({ queryKey: ["baselines"], queryFn: () => unwrap(api.GET("/api/v1/baselines")) });
}

export function useBaseline(id: string, enabled = true) {
  return useQuery({
    queryKey: ["baselines", id],
    queryFn: () =>
      unwrap(api.GET("/api/v1/baselines/{baseline_id}", { params: { path: { baseline_id: id } } })),
    enabled,
  });
}

export function useGateChecks(id: string, q: { result?: "pass" | "fail"; offset: number; limit: number }) {
  return useQuery({
    queryKey: ["baselines", id, "checks", q],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/baselines/{baseline_id}/checks", {
          params: { path: { baseline_id: id }, query: q },
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

function useRefreshBaselines() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["baselines"] });
}

export function useCreateBaseline() {
  const refresh = useRefreshBaselines();
  return useMutation({
    mutationFn: (body: Schemas["BaselineCreate"]) => unwrap(api.POST("/api/v1/baselines", { body })),
    onSuccess: refresh,
  });
}

// 审批失败多半是提案已被别人处理或更新，同样要刷新，所以用 onSettled
export function usePropose(id: string) {
  const refresh = useRefreshBaselines();
  return useMutation({
    mutationFn: (body: Schemas["ProposeRequest"]) =>
      unwrap(
        api.POST("/api/v1/baselines/{baseline_id}:propose", { params: { path: { baseline_id: id } }, body }),
      ),
    onSettled: refresh,
  });
}

/** proposed_at 一并提交：提案在页面打开期间被换掉时后端会拒绝，避免批准没看过的内容 */
export function useDecideProposal(id: string) {
  const refresh = useRefreshBaselines();
  return useMutation({
    mutationFn: ({ approve, proposedAt }: { approve: boolean; proposedAt: string }) => {
      const init = { params: { path: { baseline_id: id } }, body: { proposed_at: proposedAt } };
      return unwrap(
        approve
          ? api.POST("/api/v1/baselines/{baseline_id}:approve", init)
          : api.POST("/api/v1/baselines/{baseline_id}:reject", init),
      );
    },
    onSettled: refresh,
  });
}

export function useRunGateCheck(id: string) {
  const refresh = useRefreshBaselines();
  return useMutation({
    mutationFn: (body: Schemas["BaselineCheckRequest"]) =>
      unwrap(
        api.POST("/api/v1/baselines/{baseline_id}/check", { params: { path: { baseline_id: id } }, body }),
      ),
    onSuccess: refresh,
  });
}

// ---------------- 按标签切片 ----------------

export function useTaskSlices(taskId: string, tag: string | undefined) {
  return useQuery({
    queryKey: ["slices", taskId, tag ?? null],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/eval-tasks/{task_id}/slices", {
          params: { path: { task_id: taskId }, query: tag ? { tag } : {} },
        }),
      ),
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  });
}

export function useCompareSlices(taskIds: string[], tag: string | undefined, vs: string | undefined) {
  return useQuery({
    queryKey: ["compare-slices", taskIds, tag ?? null, vs ?? null],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/compare/slices", {
          params: { query: { task_ids: taskIds.join(","), ...(tag ? { tag } : {}), ...(vs ? { vs } : {}) } },
        }),
      ),
    enabled: taskIds.length >= 2,
    staleTime: 60_000,
    placeholderData: (prev, prevQuery) =>
      (prevQuery?.queryKey[1] as string[] | undefined)?.join() === taskIds.join() ? prev : undefined,
  });
}

// ---------------- 自动门禁 ----------------

export type AutoGate = Schemas["AutoGateView"];

export function useTaskAutoGate(taskId: string, enabled: boolean, taskDone: boolean) {
  return useQuery({
    queryKey: ["auto-gate", taskId, taskDone],
    queryFn: () =>
      unwrap(api.GET("/api/v1/eval-tasks/{task_id}/auto-gate", { params: { path: { task_id: taskId } } })),
    enabled,
    // 任务完成后 Worker 异步检查；没出结论前每 5 秒看一次（漏掉的会被定时补漏重新执行）
    refetchInterval: (q) => {
      const st = q.state.data?.status;
      return taskDone &&
        (st === "pending" || st === "running" || !q.state.data) &&
        q.state.dataUpdateCount < 120
        ? 5000
        : false;
    },
  });
}

// ---------------- 新建任务 ----------------

export function useDatasets() {
  return useQuery({ queryKey: ["datasets"], queryFn: () => unwrap(api.GET("/api/v1/datasets")) });
}

export function useVersions(datasetId: string | undefined) {
  return useQuery({
    queryKey: ["datasets", datasetId, "versions"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/datasets/{dataset_id}/versions", {
          params: { path: { dataset_id: datasetId ?? "" } },
        }),
      ),
    enabled: !!datasetId,
  });
}

export function useEndpoints() {
  return useQuery({ queryKey: ["endpoints"], queryFn: () => unwrap(api.GET("/api/v1/model-endpoints")) });
}

export function useGraders() {
  return useQuery({ queryKey: ["graders"], queryFn: () => unwrap(api.GET("/api/v1/graders")) });
}

export function useTierInfo() {
  return useQuery({
    queryKey: ["tiers"],
    queryFn: () => unwrap(api.GET("/api/v1/settings/tiers")),
    staleTime: Infinity,
  });
}

/** idemKey 每次打开表单生成一次：网络抖动导致的重复提交只会建出一个任务 */
export function useCreateTask() {
  const invalidate = useInvalidateTasks();
  return useMutation({
    mutationFn: ({ body, idemKey }: { body: EvalTaskCreate; idemKey: string }) =>
      unwrap(api.POST("/api/v1/eval-tasks", { body, params: { header: { "idempotency-key": idemKey } } })),
    onSuccess: () => invalidate(),
  });
}
