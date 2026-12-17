import type { ThemeConfig } from "antd";

/**
 * 设计 token。控制台只有一个强调元素：分数区间条（ScoreRange）。
 * 其余保持冷灰、克制；状态色只用于状态，并且总是配图标和文字。
 */
export const tokens = {
  canvas: "#F2F4F6", // 页面底色（冷灰，不用奶油色）
  surface: "#FFFFFF",
  ink: "#18212C",
  inkSecondary: "#5B6675",
  inkTertiary: "#8A94A3",
  rule: "#E3E7EC",
  action: "#1F5FBF", // 操作与链接
  // 区间条：区间带用数据蓝的浅色，均值点用深色，保证对比度
  rangeBand: "#84B9F3",
  rangeMean: "#1B64BE",
  series1: "#257DE0", // 图表第一类别色（dataviz 参考色板，已验证）
  status: {
    good: "#0AAC23",
    goodText: "#006C10",
    warning: "#FBB315",
    warningText: "#8A5A00",
    critical: "#DC3C3D",
    criticalText: "#B42324",
    neutral: "#8A94A3",
  },
} as const;

export const fontStack =
  '"IBM Plex Sans", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", "Noto Sans CJK SC", sans-serif';

export const antdTheme: ThemeConfig = {
  token: {
    colorPrimary: tokens.action,
    colorLink: tokens.action,
    colorText: tokens.ink,
    colorTextSecondary: tokens.inkSecondary,
    colorTextTertiary: tokens.inkTertiary,
    colorBorder: "#D5DBE2",
    colorBorderSecondary: tokens.rule,
    colorBgLayout: tokens.canvas,
    colorInfo: tokens.action,
    colorSuccess: tokens.status.good,
    colorWarning: tokens.status.warning,
    colorError: tokens.status.critical,
    fontFamily: fontStack,
    fontSize: 14,
    borderRadius: 6,
    borderRadiusLG: 8,
    boxShadow: "none",
    boxShadowSecondary: "0 6px 24px rgba(24, 33, 44, 0.12)",
  },
  components: {
    Layout: { headerBg: tokens.surface, headerHeight: 56, headerPadding: "0 24px" },
    Table: {
      headerBg: "#F7F8FA",
      headerColor: tokens.inkSecondary,
      headerSplitColor: "transparent",
      rowHoverBg: "#F5F8FD",
      cellPaddingBlock: 12,
    },
    Card: { headerFontSize: 15 },
  },
};
