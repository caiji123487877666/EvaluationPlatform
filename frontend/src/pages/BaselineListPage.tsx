import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Empty, Form, Input, InputNumber, Modal, Segmented, Table } from "antd";
import type { ColumnsType } from "antd/es/table";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { errorText } from "../api/client";
import { useBaselines, useCreateBaseline, type Baseline } from "../api/hooks";
import { GateBadge } from "../components/DiffRange";
import { PendingBadge, ProposalPanel } from "../components/ProposalPanel";
import { BriefScore, TaskPicker } from "../components/TaskPicker";
import { fmtTime, shortId, taskName, tierLabel } from "../format";

function CreateModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const navigate = useNavigate();
  const create = useCreateBaseline();
  const [form] = Form.useForm<{ name: string; task_id: string; effect_threshold: number }>();
  return (
    <Modal
      open={open}
      title="新建基线"
      okText="新建"
      cancelText="取消"
      destroyOnHidden
      confirmLoading={create.isPending}
      onCancel={onClose}
      onOk={() => form.submit()}
    >
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        initialValues={{ effect_threshold: 0.03 }}
        onFinish={(v) =>
          create
            .mutateAsync({ ...v, name: v.name.trim() })
            .then((b) => {
              message.success("基线已创建");
              onClose();
              navigate(`/baselines/${b.id}`);
            })
            .catch((e) => message.error(errorText(e)))
        }
      >
        <Form.Item
          name="name"
          label="名称"
          rules={[{ required: true, whitespace: true, message: "请填写名称" }]}
        >
          <Input maxLength={128} placeholder="例如 main-v1" />
        </Form.Item>
        <Form.Item name="task_id" label="基线任务" rules={[{ required: true, message: "请选择任务" }]}>
          <TaskPicker />
        </Form.Item>
        <Form.Item
          name="effect_threshold"
          label="劣化阈值"
          extra="候选比基线显著更差，且平均差距超过这个值，门禁才会拦截。"
          rules={[{ required: true, message: "请填写阈值" }]}
        >
          <InputNumber min={0} max={1} step={0.01} style={{ width: 160 }} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export default function BaselineListPage() {
  const navigate = useNavigate();
  const [sp, setSp] = useSearchParams();
  const pendingOnly = sp.get("view") === "pending";
  const [creating, setCreating] = useState(false);
  const { data, isLoading, error } = useBaselines();
  const all = data?.items ?? [];
  const pending = all.filter((b) => b.pending);

  const columns: ColumnsType<Baseline> = [
    {
      title: "基线",
      key: "name",
      render: (_, b) => (
        <div style={{ minWidth: 140 }}>
          <div style={{ fontWeight: 600 }}>{b.name}</div>
          <div className="faint num" style={{ fontSize: 12, marginTop: 2 }}>
            {shortId(b.id)}
          </div>
        </div>
      ),
    },
    {
      title: "当前基线任务",
      key: "task",
      render: (_, b) => (
        <div style={{ minWidth: 200 }}>
          <div>{b.task ? taskName(b.task) : shortId(b.task_id)}</div>
          <div className="faint" style={{ fontSize: 12, marginTop: 2 }}>
            {b.task?.model ?? "—"} · 数据集 v{b.task?.dataset_version ?? "?"} · {tierLabel(b.tier)}
          </div>
        </div>
      ),
    },
    {
      title: "总分（95% 置信区间）",
      key: "score",
      width: 240,
      render: (_, b) => <BriefScore task={b.task} />,
    },
    {
      title: "劣化阈值",
      key: "threshold",
      width: 100,
      align: "right",
      render: (_, b) => <span className="num">{b.effect_threshold}</span>,
    },
    {
      title: "最近门禁",
      key: "check",
      width: 170,
      render: (_, b) =>
        b.last_check ? (
          <div>
            <GateBadge pass={b.last_check.pass} />
            <div className="faint num" style={{ fontSize: 12 }}>
              {fmtTime(b.last_check.created_at)}
            </div>
          </div>
        ) : (
          <span className="faint">当前基线未检查过</span>
        ),
    },
    {
      title: "审批",
      key: "pending",
      width: 110,
      render: (_, b) => (b.pending ? <PendingBadge /> : <span className="faint">—</span>),
    },
  ];

  return (
    <div className="page">
      <div style={{ display: "flex", alignItems: "center", gap: 16, marginBottom: 20, flexWrap: "wrap" }}>
        <h1 className="page-title">基线与审批</h1>
        <Segmented
          value={pendingOnly ? "pending" : "all"}
          onChange={(v) => setSp(v === "pending" ? { view: "pending" } : {}, { replace: true })}
          options={[
            { label: "全部", value: "all" },
            { label: `待复核 ${pending.length}`, value: "pending" },
          ]}
        />
        <Button
          type="primary"
          icon={<PlusOutlined />}
          style={{ marginLeft: "auto" }}
          onClick={() => setCreating(true)}
        >
          新建基线
        </Button>
      </div>

      {pendingOnly ? (
        <div style={{ display: "grid", gap: 16 }}>
          {pending.map((b) => (
            <ProposalPanel key={b.id} baseline={b} proposal={b.pending!} linkToDetail />
          ))}
          {!isLoading && pending.length === 0 && (
            <div className="panel">
              <Empty description={error ? errorText(error, "加载失败") : "没有待复核的提案"} />
            </div>
          )}
        </div>
      ) : (
        <div className="panel" style={{ padding: 0, overflow: "hidden" }}>
          <Table<Baseline>
            rowKey="id"
            columns={columns}
            dataSource={all}
            loading={isLoading}
            pagination={false}
            scroll={{ x: 1000 }}
            rowClassName={() => "clickable-row"}
            onRow={(b) => ({ onClick: () => navigate(`/baselines/${b.id}`) })}
            locale={{
              emptyText: (
                <Empty
                  description={
                    error ? errorText(error, "加载失败") : "还没有基线。选一个已完成的任务作为第一条基线。"
                  }
                />
              ),
            }}
          />
        </div>
      )}
      <CreateModal open={creating} onClose={() => setCreating(false)} />
    </div>
  );
}
