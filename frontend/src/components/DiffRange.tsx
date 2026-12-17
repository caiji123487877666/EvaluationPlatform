import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  MinusOutlined,
} from "@ant-design/icons";
import { Tooltip } from "antd";
import type { ReactNode } from "react";
import type { Verdict } from "../api/hooks";
import { fmtDelta } from "../format";
import { tokens } from "../theme";

interface Props {
  diff: { mean_diff: number; ci_low: number; ci_high: number; n: number };
  /** 坐标轴为 [-domain, domain]；同一张表里的各行必须传同一个值，长度才可比 */
  domain: number;
  /** 门禁的劣化阈值（正数），画在 -threshold 处 */
  threshold?: number;
  label?: string;
}

/** 一组差值共用的坐标范围，留一点边距；最小 ±0.05，避免把噪声放大成大差距 */
export function diffDomain(diffs: { ci_low: number; ci_high: number }[], threshold = 0) {
  const max = Math.max(
    0.05,
    threshold * 1.2,
    ...diffs.flatMap((d) => [Math.abs(d.ci_low), Math.abs(d.ci_high)]),
  );
  return Math.min(1, Math.ceil(max * 1.1 * 20) / 20);
}

/** 差值区间条：与 ScoreRange 同一套画法，中间竖线是 0（没有差别） */
export function DiffRange({ diff, domain, threshold, label }: Props) {
  const pos = (v: number) => ((Math.min(Math.max(v, -domain), domain) + domain) / (2 * domain)) * 100;
  const x = (v: number) => `${pos(v)}%`;
  const width = `${Math.max(pos(diff.ci_high) - pos(diff.ci_low), 0.4)}%`;
  const ci = `[${fmtDelta(diff.ci_low)}, ${fmtDelta(diff.ci_high)}]`;
  const text = `${label ? label + "：" : ""}平均差值 ${fmtDelta(diff.mean_diff)}，95% 置信区间 ${ci}，${diff.n} 个配对样本${
    threshold !== undefined ? `，劣化阈值 −${threshold}` : ""
  }；坐标范围 ±${domain}`;
  return (
    <Tooltip title={text}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
        <div style={{ flex: 1, minWidth: 120, padding: "0 5px" }}>
          <svg
            width="100%"
            height={22}
            role="img"
            aria-label={text}
            style={{ display: "block", overflow: "visible" }}
          >
            <line
              x1="0"
              x2="100%"
              y1={11}
              y2={11}
              stroke={tokens.rule}
              strokeWidth={2}
              strokeLinecap="round"
            />
            <rect x={x(diff.ci_low)} y={6} width={width} height={10} rx={5} fill={tokens.rangeBand} />
            <line x1="50%" x2="50%" y1={1} y2={21} stroke={tokens.inkSecondary} strokeWidth={1} />
            {threshold !== undefined && (
              <line
                x1={x(-threshold)}
                x2={x(-threshold)}
                y1={1}
                y2={21}
                stroke={tokens.inkSecondary}
                strokeWidth={1}
                strokeDasharray="3 2"
              />
            )}
            <circle
              cx={x(diff.mean_diff)}
              cy={11}
              r={4}
              fill={tokens.rangeMean}
              stroke={tokens.surface}
              strokeWidth={2}
            />
          </svg>
        </div>
        <span className="num" style={{ fontWeight: 600, minWidth: 48, textAlign: "right" }}>
          {fmtDelta(diff.mean_diff)}
        </span>
        <span className="num faint" style={{ fontSize: 12, minWidth: 116, whiteSpace: "nowrap" }}>
          {ci}
        </span>
      </div>
    </Tooltip>
  );
}

/** 「图标 + 文字」的结论标记 */
export function IconLabel({
  icon,
  color,
  text,
  children,
}: {
  icon: ReactNode;
  color: string;
  text: string;
  children: ReactNode;
}) {
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 6, color: text, whiteSpace: "nowrap" }}>
      <span style={{ color, display: "inline-flex" }}>{icon}</span>
      {children}
    </span>
  );
}

export function VerdictBadge({ verdict }: { verdict: Verdict }) {
  if (verdict === "better")
    return (
      <IconLabel icon={<ArrowUpOutlined />} color={tokens.status.good} text={tokens.status.goodText}>
        显著更好
      </IconLabel>
    );
  if (verdict === "worse")
    return (
      <IconLabel
        icon={<ArrowDownOutlined />}
        color={tokens.status.critical}
        text={tokens.status.criticalText}
      >
        显著更差
      </IconLabel>
    );
  return (
    <IconLabel icon={<MinusOutlined />} color={tokens.status.neutral} text={tokens.inkSecondary}>
      分不出差别
    </IconLabel>
  );
}

export function GateBadge({ pass }: { pass: boolean }) {
  return pass ? (
    <IconLabel icon={<CheckCircleFilled />} color={tokens.status.good} text={tokens.status.goodText}>
      通过
    </IconLabel>
  ) : (
    <IconLabel icon={<CloseCircleFilled />} color={tokens.status.critical} text={tokens.status.criticalText}>
      显著劣化
    </IconLabel>
  );
}
