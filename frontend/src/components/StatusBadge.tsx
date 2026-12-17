import {
  CheckCircleFilled,
  ClockCircleOutlined,
  CloseCircleFilled,
  LoadingOutlined,
  PauseCircleFilled,
  StopOutlined,
} from "@ant-design/icons";
import type { ReactNode } from "react";
import type { TaskStatus } from "../api/hooks";
import { tokens } from "../theme";

const META: Record<TaskStatus, { label: string; color: string; text: string; icon: ReactNode }> = {
  pending: {
    label: "排队中",
    color: tokens.status.neutral,
    text: tokens.inkSecondary,
    icon: <ClockCircleOutlined />,
  },
  running: { label: "运行中", color: tokens.action, text: tokens.action, icon: <LoadingOutlined /> },
  paused: {
    label: "已暂停",
    color: tokens.status.warning,
    text: tokens.status.warningText,
    icon: <PauseCircleFilled />,
  },
  done: {
    label: "已完成",
    color: tokens.status.good,
    text: tokens.status.goodText,
    icon: <CheckCircleFilled />,
  },
  failed: {
    label: "失败",
    color: tokens.status.critical,
    text: tokens.status.criticalText,
    icon: <CloseCircleFilled />,
  },
  cancelled: {
    label: "已取消",
    color: tokens.status.neutral,
    text: tokens.inkSecondary,
    icon: <StopOutlined />,
  },
};

export const statusLabel = (s: TaskStatus) => META[s].label;

/** 状态永远是「图标 + 文字」，不只靠颜色 */
export function StatusBadge({ status }: { status: TaskStatus }) {
  const m = META[status];
  return (
    <span
      style={{ display: "inline-flex", alignItems: "center", gap: 6, color: m.text, whiteSpace: "nowrap" }}
    >
      <span style={{ color: m.color, display: "inline-flex" }}>{m.icon}</span>
      {m.label}
    </span>
  );
}
