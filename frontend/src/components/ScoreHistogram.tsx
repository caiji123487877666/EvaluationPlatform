import { BarChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import { useEffect, useRef } from "react";
import { tokens, fontStack } from "../theme";

echarts.use([BarChart, GridComponent, TooltipComponent, SVGRenderer]);

export interface Bin {
  lo: number;
  hi: number;
  count: number;
}

const binLabel = (b: Bin) => `${b.lo.toFixed(1)}–${b.hi.toFixed(1)}`;

/**
 * 样本总分分布（10 个等宽区间）。单一序列，用数据蓝；点击柱子跳到该分数段的样本列表。
 */
export function ScoreHistogram({ bins, onPick }: { bins: Bin[]; onPick?: (b: Bin) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const pickRef = useRef(onPick);
  pickRef.current = onPick;

  useEffect(() => {
    if (!ref.current) return;
    const chart = echarts.init(ref.current, undefined, { renderer: "svg" });
    const total = bins.reduce((a, b) => a + b.count, 0) || 1;
    chart.setOption({
      animation: false,
      textStyle: { fontFamily: fontStack },
      grid: { left: 8, right: 8, top: 16, bottom: 4, containLabel: true },
      tooltip: {
        trigger: "item",
        backgroundColor: tokens.surface,
        borderColor: tokens.rule,
        textStyle: { color: tokens.ink, fontSize: 13 },
        formatter: (p: { dataIndex: number }) => {
          const b = bins[p.dataIndex];
          return `总分 ${binLabel(b)}<br/><b>${b.count}</b> 个样本（${((b.count / total) * 100).toFixed(1)}%）<br/><span style="color:${tokens.inkTertiary}">点击查看这些样本</span>`;
        },
      },
      xAxis: {
        type: "category",
        data: bins.map(binLabel),
        axisTick: { show: false },
        axisLine: { lineStyle: { color: tokens.rule } },
        axisLabel: { color: tokens.inkSecondary, fontSize: 11 },
      },
      yAxis: {
        type: "value",
        minInterval: 1,
        splitLine: { lineStyle: { color: "#EEF1F4" } },
        axisLabel: { color: tokens.inkTertiary, fontSize: 11 },
      },
      series: [
        {
          type: "bar",
          data: bins.map((b) => b.count),
          barCategoryGap: "12%",
          itemStyle: { color: tokens.series1, borderRadius: [4, 4, 0, 0] },
          emphasis: { itemStyle: { color: tokens.rangeMean } },
          cursor: "pointer",
        },
      ],
    });
    chart.on("click", (p) => pickRef.current?.(bins[p.dataIndex as number]));
    const ro = new ResizeObserver(() => chart.resize());
    ro.observe(ref.current);
    return () => {
      ro.disconnect();
      chart.dispose();
    };
  }, [bins]);

  return <div ref={ref} style={{ width: "100%", height: 220 }} role="img" aria-label="样本总分分布柱状图" />;
}

/** 同一份数据的表格视图（无障碍与精确数值） */
export function ScoreHistogramTable({ bins, onPick }: { bins: Bin[]; onPick?: (b: Bin) => void }) {
  const total = bins.reduce((a, b) => a + b.count, 0) || 1;
  return (
    <table className="num" style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
      <thead>
        <tr style={{ color: tokens.inkSecondary, textAlign: "left" }}>
          <th style={{ padding: "6px 8px", fontWeight: 500 }}>总分区间</th>
          <th style={{ padding: "6px 8px", fontWeight: 500, textAlign: "right" }}>样本数</th>
          <th style={{ padding: "6px 8px", fontWeight: 500, textAlign: "right" }}>占比</th>
        </tr>
      </thead>
      <tbody>
        {bins.map((b) => (
          <tr key={b.lo} style={{ borderTop: `1px solid ${tokens.rule}` }}>
            <td style={{ padding: "6px 8px" }}>
              {onPick && b.count > 0 ? <a onClick={() => onPick(b)}>{binLabel(b)}</a> : binLabel(b)}
            </td>
            <td style={{ padding: "6px 8px", textAlign: "right" }}>{b.count}</td>
            <td style={{ padding: "6px 8px", textAlign: "right" }}>
              {((b.count / total) * 100).toFixed(1)}%
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
