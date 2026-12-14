/* 访问令牌：从启动地址的 ?token= 自举，存入 sessionStorage，供所有请求携带。
 *
 * mini-agent 的本地接口需要一次性 token（见后端 interfaces/web/security.py）：
 * 启动时会打印形如 http://127.0.0.1:8000/?token=XXXX 的地址。页面加载后把 token
 * 从地址栏取出（并从地址栏抹掉，避免留在历史/被拷贝），之后每次请求用
 * Authorization: Bearer 携带。token 只存在本标签页的 sessionStorage，关闭即失效。
 */

const TOKEN_KEY = "mini-agent:token";

export function captureTokenFromUrl() {
  try {
    const url = new URL(window.location.href);
    const token = url.searchParams.get("token");
    if (!token) {
      return;
    }
    window.sessionStorage.setItem(TOKEN_KEY, token);
    url.searchParams.delete("token");
    const cleaned = `${url.pathname}${url.search}${url.hash}`;
    window.history.replaceState({}, "", cleaned);
  } catch (_) {
    // 隐私模式或异常情况下静默降级：届时请求会收到 401，界面会给出提示。
  }
}

export function getToken() {
  try {
    return window.sessionStorage.getItem(TOKEN_KEY) || "";
  } catch (_) {
    return "";
  }
}

export function authHeaders() {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}
