import { Tag } from "antd";
import type { SampleFlag } from "../api/hooks";

export const FLAG_META: Record<SampleFlag, { label: string; hint: string; color: string }> = {
  veto: { label: "规则否决", hint: "规则评分器未通过，该轮记 0 分", color: "red" },
  gen_failed: { label: "推理失败", hint: "模型调用失败，该轮记 0 分", color: "red" },
  grader_error: {
    label: "评分器出错",
    hint: "评分器自身出错（如评委输出无法解析），该结果不计入均值",
    color: "orange",
  },
  missing: { label: "缺失轮次", hint: "该轮没有任何有效质量分，不计入均值", color: "orange" },
  high_variance: {
    label: "高方差",
    hint: "同一评分器在多次运行间分差超过 0.3，模型输出不稳定",
    color: "purple",
  },
};

export const FLAG_ORDER: SampleFlag[] = ["veto", "gen_failed", "grader_error", "missing", "high_variance"];

export function FlagTag({ flag }: { flag: SampleFlag }) {
  const m = FLAG_META[flag];
  return (
    <Tag color={m.color} title={m.hint} style={{ marginInlineEnd: 4 }}>
      {m.label}
    </Tag>
  );
}
