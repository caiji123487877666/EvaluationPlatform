import { LogoutOutlined } from "@ant-design/icons";
import { useQueryClient } from "@tanstack/react-query";
import { Button, Dropdown, Layout } from "antd";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { tokenStore } from "../api/client";
import { useMe } from "../api/hooks";
import { tokens } from "../theme";

/** 品牌标：0–1 轨道上的区间带与均值点，就是平台的核心图形 */
function Wordmark() {
  return (
    <NavLink to="/tasks" style={{ display: "flex", alignItems: "center", gap: 10, color: tokens.ink }}>
      <svg width="28" height="28" viewBox="0 0 32 32" aria-hidden>
        <rect width="32" height="32" rx="7" fill={tokens.ink} />
        <line x1="7" x2="25" y1="16" y2="16" stroke="#3A4656" strokeWidth="2" strokeLinecap="round" />
        <rect x="11" y="12" width="12" height="8" rx="4" fill="#84B9F3" />
        <circle cx="17" cy="16" r="3.6" fill="#fff" />
      </svg>
      <span style={{ fontWeight: 600, fontSize: 16 }}>评测平台</span>
    </NavLink>
  );
}

const navStyle = ({ isActive }: { isActive: boolean }) => ({
  display: "flex",
  alignItems: "center",
  height: "100%",
  boxSizing: "border-box" as const,
  padding: "2px 2px 0",
  color: isActive ? tokens.ink : tokens.inkSecondary,
  fontWeight: isActive ? 600 : 400,
  borderBottom: `2px solid ${isActive ? tokens.ink : "transparent"}`,
});

export function AppShell() {
  const me = useMe();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const logout = () => {
    tokenStore.clear();
    qc.clear();
    navigate("/login", { replace: true });
  };

  return (
    <Layout style={{ minHeight: "100%" }}>
      <Layout.Header
        style={{ display: "flex", alignItems: "center", gap: 32, borderBottom: `1px solid ${tokens.rule}` }}
      >
        <Wordmark />
        <nav style={{ display: "flex", gap: 24, height: "100%" }}>
          <NavLink to="/tasks" style={navStyle}>
            评测任务
          </NavLink>
          <NavLink to="/baselines" style={navStyle}>
            基线与审批
          </NavLink>
        </nav>
        <div style={{ marginLeft: "auto" }}>
          <Dropdown
            menu={{
              items: [{ key: "logout", icon: <LogoutOutlined />, label: "退出登录", onClick: logout }],
            }}
            trigger={["click"]}
          >
            <Button type="text">{me.data?.display_name ?? "…"}</Button>
          </Dropdown>
        </div>
      </Layout.Header>
      <Layout.Content>
        <Outlet />
      </Layout.Content>
    </Layout>
  );
}
