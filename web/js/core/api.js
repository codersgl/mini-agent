/* HTTP 传输层：统一 JSON 头与错误信息提取。 */

export async function api(path, options = {}) {
  const { headers, ...rest } = options;
  const response = await fetch(path, {
    ...rest,
    headers: {
      Accept: "application/json",
      ...(options.body ? { "Content-Type": "application/json" } : {}),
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
