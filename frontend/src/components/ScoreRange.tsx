import { Tooltip } from "antd";
import { tokens } from "../theme";
import { fmtScore } from "../format";

interface Props {
  mean: number;
  low: number;
  high: number;
  n?: number;
  /** sm：表格单元格；md：评分器行；lg：报告页总分 */
  size?: "sm" | "md" | "lg";
  label?: string;
}

const pct = (v: number) => `${Math.min(Math.max(v, 0), 1) * 100}%`;

/**
 * 分数区间条：平台“不报裸分”的视觉表达。
 * 0–1 的轨道上，浅色带是 95% 置信区间，深色点是均值。
 * 用百分比坐标绘制，宽度随容器自适应。
 */
export function ScoreRange({ mean, low, high, n, size = "sm", label }: Props) {
  const h = size === "lg" ? 44 : size === "md" ? 22 : 18;
  const trackY = size === "lg" ? 16 : h / 2;
  const bandH = size === "lg" ? 14 : 10;
  const r = size === "lg" ? 7 : 4;
  const text = `${label ? label + "：" : ""}均值 ${fmtScore(mean)}，95% 置信区间 [${fmtScore(low)}, ${fmtScore(high)}]${
    n !== undefined ? `，${n} 个样本` : ""
  }`;
  const bandWidth = `${Math.max(Math.min(high, 1) - Math.max(low, 0), 0.004) * 100}%`;

  const svg = (
    <svg
      width="100%"
      height={h}
      role="img"
      aria-label={text}
      style={{ display: "block", overflow: "visible" }}
    >
      <line
        x1="0"
        x2="100%"
        y1={trackY}
        y2={trackY}
        stroke={tokens.rule}
        strokeWidth={2}
        strokeLinecap="round"
      />
      {size === "lg" &&
        [0, 0.25, 0.5, 0.75, 1].map((t) => (
          <g key={t}>
            <line x1={pct(t)} x2={pct(t)} y1={trackY - 4} y2={trackY + 4} stroke="#C9D0D8" strokeWidth={1} />
            <text
              x={pct(t)}
              y={h - 2}
              fontSize={11}
              fill={tokens.inkTertiary}
              textAnchor={t === 0 ? "start" : t === 1 ? "end" : "middle"}
              className="num"
            >
              {t}
            </text>
          </g>
        ))}
      <rect
        x={pct(Math.max(low, 0))}
        y={trackY - bandH / 2}
        width={bandWidth}
        height={bandH}
        rx={bandH / 2}
        fill={tokens.rangeBand}
      />
      <circle
        cx={pct(mean)}
        cy={trackY}
        r={r}
        fill={tokens.rangeMean}
        stroke={tokens.surface}
        strokeWidth={2}
      />
    </svg>
  );

  if (size === "lg") return svg;
  return (
    <Tooltip title={text}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
        <div style={{ flex: 1, minWidth: size === "md" ? 120 : 72, padding: "0 5px" }}>{svg}</div>
        <span className="num" style={{ fontWeight: 600, minWidth: 40, textAlign: "right" }}>
          {fmtScore(mean)}
        </span>
        {size === "md" && (
          <span className="num faint" style={{ fontSize: 12, minWidth: 104 }}>
            [{fmtScore(low)}, {fmtScore(high)}]
          </span>
        )}
      </div>
    </Tooltip>
  );
}

/** 单个样本分数：没有置信区间，只画到均值的实心条 */
export function ScoreBar({ score }: { score: number | null | undefined }) {
  if (score === null || score === undefined) {
    return <span className="faint">无分数</span>;
  }
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
      <div style={{ width: 56, height: 6, borderRadius: 3, background: tokens.rule, overflow: "hidden" }}>
        <div style={{ width: pct(score), height: "100%", background: tokens.rangeMean, borderRadius: 3 }} />
      </div>
      <span className="num" style={{ fontWeight: 600 }}>
        {fmtScore(score, 2)}
      </span>
    </div>
  );
}
