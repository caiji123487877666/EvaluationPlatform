import createClient, { type Middleware } from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];

const TOKEN_KEY = "evalplatform.token";

// 浏览器存储在隐私模式等场景可能不可用，读写都要兜底
export const tokenStore = {
  get(): string | null {
    try {
      return window.localStorage.getItem(TOKEN_KEY);
    } catch {
      return null;
    }
  },
  set(token: string) {
    try {
      window.localStorage.setItem(TOKEN_KEY, token);
    } catch {
      /* 忽略：本次会话内仍可用内存中的登录态 */
    }
  },
  clear() {
    try {
      window.localStorage.removeItem(TOKEN_KEY);
    } catch {
      /* 同上 */
    }
  },
};

/** 后端错误统一形如 {detail: {error: {code, message}}} 或 {error: {code, message}} */
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

/** 给用户看的错误文案：后端有明确说明就用后端的 */
export const errorText = (e: unknown, fallback = "操作失败，请重试") =>
  e instanceof ApiError ? e.message : fallback;

function toApiError(status: number, body: unknown): ApiError {
  const b = body as { detail?: unknown; error?: { code?: string; message?: string } } | undefined;
  const inner = (b?.detail as { error?: { code?: string; message?: string } } | undefined)?.error ?? b?.error;
  if (inner?.message) return new ApiError(status, inner.code ?? "ERROR", inner.message);
  if (Array.isArray(b?.detail)) return new ApiError(status, "VALIDATION", "请求参数不合法");
  return new ApiError(status, "HTTP_" + status, `请求失败（HTTP ${status}）`);
}

const auth: Middleware = {
  onRequest({ request }) {
    const token = tokenStore.get();
    if (token) request.headers.set("Authorization", `Bearer ${token}`);
    return request;
  },
  onResponse({ response, request }) {
    if (response.status === 401 && !request.url.includes("/auth/login")) {
      tokenStore.clear();
      const here = window.location.pathname + window.location.search;
      if (!window.location.pathname.startsWith("/login")) {
        window.location.assign(`/login?from=${encodeURIComponent(here)}`);
      }
    }
    return response;
  },
};

export const api = createClient<paths>({ baseUrl: "" });
api.use(auth);

/** 把 openapi-fetch 的 {data, error, response} 变成「成功返回数据、失败抛 ApiError」 */
export async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await call;
  if (error !== undefined || !response.ok) throw toApiError(response.status, error);
  return data as T;
}
