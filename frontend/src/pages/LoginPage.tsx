import { Alert, Button, Form, Input } from "antd";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError, tokenStore, unwrap } from "../api/client";
import { tokens } from "../theme";

export default function LoginPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const onFinish = async (v: { username: string; password: string }) => {
    setLoading(true);
    setError(null);
    try {
      const res = await unwrap(api.POST("/api/v1/auth/login", { body: v }));
      tokenStore.set(res.access_token);
      const from = params.get("from");
      navigate(from && from.startsWith("/") && !from.startsWith("//") ? from : "/tasks", { replace: true });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "无法连接服务，请检查网络后重试");
    } finally {
      setLoading(false);
    }
  };

  return (
    <main
      style={{
        minHeight: "100%",
        display: "grid",
        placeItems: "center",
        padding: 24,
        background: tokens.canvas,
      }}
    >
      <div style={{ width: "100%", maxWidth: 360 }}>
        <svg width="100%" height="28" aria-hidden style={{ display: "block", marginBottom: 28 }}>
          <line x1="0" x2="100%" y1="14" y2="14" stroke="#D5DBE2" strokeWidth="2" strokeLinecap="round" />
          <rect x="58%" y="7" width="22%" height="14" rx="7" fill={tokens.rangeBand} />
          <circle cx="69%" cy="14" r="7" fill={tokens.rangeMean} stroke="#fff" strokeWidth="2" />
        </svg>
        <h1 className="page-title" style={{ marginBottom: 6 }}>
          登录评测平台
        </h1>
        <p className="muted" style={{ margin: "0 0 24px" }}>
          账号由平台管理员开通。
        </p>
        <Form layout="vertical" onFinish={onFinish} requiredMark={false} disabled={loading}>
          <Form.Item label="用户名" name="username" rules={[{ required: true, message: "请输入用户名" }]}>
            <Input autoComplete="username" autoFocus size="large" />
          </Form.Item>
          <Form.Item label="密码" name="password" rules={[{ required: true, message: "请输入密码" }]}>
            <Input.Password autoComplete="current-password" size="large" />
          </Form.Item>
          {error && <Alert type="error" showIcon title={error} style={{ marginBottom: 16 }} />}
          <Button type="primary" htmlType="submit" size="large" block loading={loading}>
            登录
          </Button>
        </Form>
      </div>
    </main>
  );
}
