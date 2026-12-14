/* HTTP 传输层：统一 JSON 头、鉴权头与错误信息提取。 */

import { authHeaders } from "./auth.js";

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

export async function api(path, options = {}) {
  const { headers, ...rest } = options;
  const method = (rest.method || "GET").toUpperCase();
  const changing = !SAFE_METHODS.has(method);
  const response = await fetch(path, {
    ...rest,
    headers: {
      Accept: "application/json",
      // 改写类请求统一带 JSON 头：后端据此挡跨站表单 CSRF（无 body 的 POST/DELETE 也带上）。
      ...(changing ? { "Content-Type": "application/json" } : {}),
      ...authHeaders(),
      ...(headers || {}),
    },
  });

  if (!response.ok) {
    const error = new Error(await readError(response));
    error.status = response.status;
    throw error;
  }
  return response;
}

export async function readError(response) {
  let detail = `HTTP ${response.status}`;
  try {
    const data = await response.json();
    if (data && data.detail) {
      detail =
        typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    }
  } catch (_) {
    // Non-JSON error body: keep the HTTP status.
  }
  return detail;
}
