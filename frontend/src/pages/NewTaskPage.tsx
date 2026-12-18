import { DeleteOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Breadcrumb,
  Button,
  Form,
  Input,
  InputNumber,
  Segmented,
  Select,
  Space,
  Tag,
} from "antd";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { errorText } from "../api/client";
import {
  useBaselines,
  useCreateTask,
  useDatasets,
  useEndpoints,
  useGraders,
  useTierInfo,
  useVersions,
  type EvalTaskCreate,
  type GraderItem,
} from "../api/hooks";
import { fmtInt, fmtTime, graderTypeLabel } from "../format";

interface GraderPick {
  grader_id: string;
  weight: number;
}

interface FormValues {
  name: string;
  dataset_id?: string;
  dataset_version_id?: string;
  endpoint_id?: string;
  graders: GraderPick[];
  judge_endpoint_id?: string;
  tier: "smoke" | "full";
  n_runs: number;
  budget_tokens?: number | null;
  temperature?: number | null;
  max_tokens?: number | null;
  gate_baseline_id?: string;
}

const graderLabel = (g: GraderItem) => `${g.name} v${g.version}（${graderTypeLabel[g.type] ?? g.type}）`;

/** 评分器与权重：受控表单项，value 为 [{grader_id, weight}] */
function GraderList({
  value = [],
  onChange,
  graders,
}: {
  value?: GraderPick[];
  onChange?: (v: GraderPick[]) => void;
  graders: GraderItem[];
}) {
  const byId = new Map(graders.map((g) => [g.id, g]));
  const picked = new Set(value.map((v) => v.grader_id));
  // 同名评分器只能选一个版本，避免同一套规则被算两遍
  const pickedNames = new Set(value.map((v) => byId.get(v.grader_id)?.name));
  const set = (i: number, patch: Partial<GraderPick>) =>
    onChange?.(value.map((v, j) => (j === i ? { ...v, ...patch } : v)));
  const total = value.reduce((s, v) => s + (v.weight || 0), 0);

  return (
    <div style={{ display: "grid", gap: 8 }}>
      {value.map((v, i) => {
        const g = byId.get(v.grader_id);
        return (
          <div key={v.grader_id} style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span style={{ flex: 1, minWidth: 0 }}>{g ? graderLabel(g) : v.grader_id}</span>
            {g?.type === "rule" ? (
              <span className="faint" style={{ fontSize: 12 }}>
                一票否决，不计权重
              </span>
            ) : (
              <>
                <span className="faint" style={{ fontSize: 12 }}>
                  权重
                </span>
                <InputNumber
                  size="small"
                  min={0.1}
                  max={100}
                  step={0.5}
                  value={v.weight}
                  aria-label={`${g?.name ?? ""} 的权重`}
                  onChange={(w) => set(i, { weight: w ?? 1 })}
                  style={{ width: 80 }}
                />
                <span className="faint num" style={{ fontSize: 12, width: 44, textAlign: "right" }}>
                  {total > 0 ? `${Math.round(((v.weight || 0) / total) * 100)}%` : ""}
                </span>
              </>
            )}
            <Button
              type="text"
              size="small"
              icon={<DeleteOutlined />}
              aria-label={`移除 ${g?.name ?? "评分器"}`}
              onClick={() => onChange?.(value.filter((_, j) => j !== i))}
            />
          </div>
        );
      })}
      <Select
        placeholder="添加评分器"
        value={null}
        showSearch={{ optionFilterProp: "label" }}
        onChange={(id: string) => id && onChange?.([...value, { grader_id: id, weight: 1 }])}
        options={graders
          .filter((g) => !picked.has(g.id))
          .map((g) => ({ value: g.id, label: graderLabel(g), disabled: pickedNames.has(g.name) }))}
      />
    </div>
  );
}

export default function NewTaskPage() {
  const { message } = App.useApp();
  const navigate = useNavigate();
  const [form] = Form.useForm<FormValues>();
  // 每次打开表单一个幂等键：重复点击或网络重试只会建出一个任务
  const [idemKey] = useState(() => crypto.randomUUID());
  const create = useCreateTask();

  const datasets = useDatasets();
  const endpoints = useEndpoints();
  const graders = useGraders();
  const baselines = useBaselines();
  const tierInfo = useTierInfo();

  const datasetId = Form.useWatch("dataset_id", form);
  const versionId = Form.useWatch("dataset_version_id", form);
  const endpointId = Form.useWatch("endpoint_id", form);
  const picks = Form.useWatch("graders", form) ?? [];
  const tier = Form.useWatch("tier", form) ?? "smoke";
  const nRuns = Form.useWatch("n_runs", form) ?? 1;
  const versions = useVersions(datasetId);

  // 换数据集时默认选最新版本
  useEffect(() => {
    const latest = versions.data?.items[0];
    if (latest && !versions.data?.items.some((v) => v.id === form.getFieldValue("dataset_version_id"))) {
      form.setFieldValue("dataset_version_id", latest.id);
    }
  }, [versions.data, form]);

  const graderById = useMemo(
    () => new Map((graders.data?.items ?? []).map((g) => [g.id, g])),
    [graders.data],
  );
  const needsJudge = picks.some((p) => graderById.get(p.grader_id)?.type === "judge");
  const version = versions.data?.items.find((v) => v.id === versionId);
  const dataset = datasets.data?.items.find((d) => d.id === datasetId);
  const matchingBaselines = (baselines.data?.items ?? []).filter(
    (b) => b.dataset_version_id === versionId && b.tier === tier,
  );

  // 条件变了，已选的基线不再匹配时清掉
  useEffect(() => {
    const cur = form.getFieldValue("gate_baseline_id");
    if (cur && baselines.data && !matchingBaselines.some((b) => b.id === cur)) {
      form.setFieldValue("gate_baseline_id", undefined);
    }
  });

  const plannedSamples = version
    ? tier === "smoke"
      ? Math.min(version.sample_count, tierInfo.data?.smoke_sample_size ?? version.sample_count)
      : version.sample_count
    : null;

  const submit = (v: FormValues) => {
    const params: Record<string, number> = {};
    if (v.temperature != null) params.temperature = v.temperature;
    if (v.max_tokens != null) params.max_tokens = v.max_tokens;
    const body: EvalTaskCreate = {
      name: v.name?.trim() ?? "",
      dataset_version_id: v.dataset_version_id!,
      endpoint_id: v.endpoint_id!,
      graders: v.graders,
      judge_endpoint_id: needsJudge ? v.judge_endpoint_id : null,
      prompt_params: params,
      tier: v.tier,
      n_runs: v.n_runs,
      budget_tokens: v.budget_tokens ?? null,
      gate_baseline_id: v.gate_baseline_id ?? null,
    };
    create
      .mutateAsync({ body, idemKey })
      .then((t) => {
        message.success("任务已提交");
        navigate(`/tasks/${t.id}`);
      })
      .catch((e) => message.error(errorText(e, "提交失败")));
  };

  const loadError = [datasets, endpoints, graders].find((q) => q.error)?.error;

  return (
    <div className="page" style={{ maxWidth: 760 }}>
      <Breadcrumb
        style={{ marginBottom: 8 }}
        items={[{ title: <Link to="/tasks">评测任务</Link> }, { title: "新建任务" }]}
      />
      <h1 className="page-title" style={{ marginBottom: 20 }}>
        新建任务
      </h1>
      {loadError && (
        <Alert
          type="error"
          showIcon
          title={errorText(loadError, "选项加载失败")}
          style={{ marginBottom: 16 }}
        />
      )}

      <Form<FormValues>
        form={form}
        layout="vertical"
        requiredMark="optional"
        initialValues={{ tier: "smoke", n_runs: 1, graders: [] }}
        onFinish={submit}
        disabled={create.isPending}
      >
        <section className="panel" aria-labelledby="what-h" style={{ marginBottom: 16 }}>
          <h2 id="what-h" className="panel-title">
            评什么
          </h2>
          <Form.Item name="name" label="任务名称" extra="不填时列表里显示任务 ID。">
            <Input maxLength={256} placeholder="例如 客服模型 v2 冒烟" />
          </Form.Item>
          <Space.Compact block style={{ gap: 12, display: "flex", flexWrap: "wrap" }}>
            <Form.Item
              name="dataset_id"
              label="数据集"
              rules={[{ required: true, message: "请选择数据集" }]}
              style={{ flex: "2 1 260px" }}
            >
              <Select
                placeholder="选择数据集"
                loading={datasets.isLoading}
                showSearch={{ optionFilterProp: "label" }}
                onChange={() => form.setFieldValue("dataset_version_id", undefined)}
                options={(datasets.data?.items ?? []).map((d) => ({ value: d.id, label: d.name }))}
                optionRender={(o) => {
                  const d = datasets.data?.items.find((x) => x.id === o.value);
                  return (
                    <span>
                      {o.label} {d?.is_holdout && <Tag style={{ marginLeft: 4 }}>hold-out</Tag>}
                    </span>
                  );
                }}
              />
            </Form.Item>
            <Form.Item
              name="dataset_version_id"
              label="版本"
              rules={[{ required: true, message: "请选择版本" }]}
              style={{ flex: "1 1 160px" }}
            >
              <Select
                placeholder={datasetId ? "选择版本" : "先选数据集"}
                disabled={!datasetId}
                loading={versions.isLoading}
                options={(versions.data?.items ?? []).map((v, i) => ({
                  value: v.id,
                  label: `v${v.version}${i === 0 ? "（最新）" : ""}`,
                }))}
                optionRender={(o) => {
                  const v = versions.data?.items.find((x) => x.id === o.value);
                  return (
                    <div>
                      <div>{o.label}</div>
                      <div className="faint" style={{ fontSize: 12 }}>
                        {fmtInt(v?.sample_count)} 条 · {fmtTime(v?.created_at)}
                        {v?.commit_msg ? ` · ${v.commit_msg}` : ""}
                      </div>
                    </div>
                  );
                }}
              />
            </Form.Item>
          </Space.Compact>
          {dataset?.is_holdout && (
            <Alert
              type="info"
              showIcon
              title="hold-out 数据集只用于发布前终验：报告里只显示分数，看不到样本内容。"
              style={{ marginBottom: 16 }}
            />
          )}
          <Form.Item
            name="endpoint_id"
            label="被评模型"
            rules={[{ required: true, message: "请选择模型端点" }]}
          >
            <Select
              placeholder="选择模型端点"
              loading={endpoints.isLoading}
              showSearch={{ optionFilterProp: "label" }}
              options={(endpoints.data?.items ?? []).map((e) => ({
                value: e.id,
                label: `${e.name}（${e.model}）`,
              }))}
            />
          </Form.Item>
        </section>

        <section className="panel" aria-labelledby="how-h" style={{ marginBottom: 16 }}>
          <h2 id="how-h" className="panel-title">
            怎么评分
          </h2>
          <Form.Item
            name="graders"
            label="评分器"
            rules={[{ required: true, type: "array", min: 1, message: "至少选一个评分器" }]}
            extra="规则评分器不通过时该样本记 0；其余评分器按权重加权。"
          >
            <GraderList graders={graders.data?.items ?? []} />
          </Form.Item>
          {needsJudge && (
            <Form.Item
              name="judge_endpoint_id"
              label="评委模型"
              dependencies={["endpoint_id"]}
              rules={[
                { required: true, message: "选了 LLM 评委评分器，需要指定评委模型" },
                {
                  validator: (_, v) =>
                    v && v === endpointId
                      ? Promise.reject(new Error("评委不能与被评模型是同一个端点"))
                      : Promise.resolve(),
                },
              ]}
            >
              <Select
                placeholder="选择评委端点"
                options={(endpoints.data?.items ?? []).map((e) => ({
                  value: e.id,
                  label: `${e.name}（${e.model}）`,
                  disabled: e.id === endpointId,
                }))}
              />
            </Form.Item>
          )}
        </section>

        <section className="panel" aria-labelledby="run-h" style={{ marginBottom: 16 }}>
          <h2 id="run-h" className="panel-title">
            运行
          </h2>
          <Form.Item name="tier" label="层级">
            <Segmented
              options={[
                { value: "smoke", label: `冒烟（抽 ${fmtInt(tierInfo.data?.smoke_sample_size ?? 150)} 条）` },
                { value: "full", label: "全量" },
              ]}
            />
          </Form.Item>
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
            <Form.Item
              name="n_runs"
              label="每个样本跑几次"
              rules={[{ required: true, message: "请填写" }]}
              style={{ flex: "1 1 240px" }}
            >
              <InputNumber min={1} max={10} precision={0} style={{ width: "100%" }} />
            </Form.Item>
            <Form.Item
              name="budget_tokens"
              label="token 预算"
              extra="超过 120% 自动暂停"
              style={{ flex: "1 1 240px" }}
            >
              <InputNumber min={1} precision={0} style={{ width: "100%" }} placeholder="不限" />
            </Form.Item>
            <Form.Item name="temperature" label="temperature" style={{ flex: "1 1 240px" }}>
              <InputNumber min={0} max={2} step={0.1} style={{ width: "100%" }} placeholder="端点默认" />
            </Form.Item>
            <Form.Item name="max_tokens" label="max_tokens" style={{ flex: "1 1 240px" }}>
              <InputNumber min={1} precision={0} style={{ width: "100%" }} placeholder="端点默认" />
            </Form.Item>
          </div>
          {plannedSamples !== null && (
            <p className="muted" style={{ margin: 0, fontSize: 13 }}>
              预计 <span className="num">{fmtInt(plannedSamples)}</span> 个样本 ×{" "}
              <span className="num">{nRuns}</span> 次 ={" "}
              <span className="num">{fmtInt(plannedSamples * nRuns)}</span> 次模型调用
            </p>
          )}
        </section>

        <section className="panel" aria-labelledby="gate-h" style={{ marginBottom: 20 }}>
          <h2 id="gate-h" className="panel-title">
            完成后自动门禁
          </h2>
          <p className="panel-note">
            任务跑完后自动和所选基线比较，结果会显示在报告页，并发到通知群。只列出数据集版本和层级都与本任务相同的基线。
          </p>
          <Form.Item name="gate_baseline_id" style={{ marginBottom: 0 }}>
            <Select
              allowClear
              placeholder={
                !versionId
                  ? "先选数据集版本"
                  : matchingBaselines.length
                    ? "不做自动门禁"
                    : "没有匹配的基线，不做自动门禁"
              }
              disabled={!versionId || matchingBaselines.length === 0}
              options={matchingBaselines.map((b) => ({ value: b.id, label: b.name }))}
            />
          </Form.Item>
        </section>

        <Space>
          <Button type="primary" htmlType="submit" loading={create.isPending}>
            提交任务
          </Button>
          <Button onClick={() => navigate("/tasks")} disabled={false}>
            取消
          </Button>
        </Space>
      </Form>
    </div>
  );
}
