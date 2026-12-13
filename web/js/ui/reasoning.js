/* 思考强度设置：本地记住选择，并在会话就绪后下发给服务端。 */

import { api } from "../core/api.js";
import { REASONING_OPTIONS, STORAGE_KEYS } from "../core/config.js";
import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { readStorage, writeStorage } from "../core/storage.js";
import { toast } from "./toast.js";

export function initReasoning() {
  for (const option of REASONING_OPTIONS) {
    const node = document.createElement("option");
    node.value = option.value;
    node.textContent = option.label;
    els.reasoning.append(node);
  }

  const stored = readStorage(STORAGE_KEYS.reasoning) ?? "";
  els.reasoning.value = stored;
  els.reasoning.addEventListener("change", () => {
    const value = els.reasoning.value;
    writeStorage(STORAGE_KEYS.reasoning, value);
    pushReasoning(value);
  });
}

/* 会话切换后把本地选择同步到新建的 Agent。 */
export async function syncReasoning() {
  const stored = readStorage(STORAGE_KEYS.reasoning) ?? "";
  els.reasoning.value = stored;
  // 旧版本或手工写入的非法值会落回空选项，这里以 select 的实际值为准。
  await pushReasoning(els.reasoning.value);
}

async function pushReasoning(value) {
  if (!state.sessionId) {
    return;
  }
  try {
    const response = await api(
      `/sessions/${encodeURIComponent(state.sessionId)}/settings`,
      {
        method: "PATCH",
        body: JSON.stringify({ reasoning_effort: value || null }),
      },
    );
    const data = await response.json();
    els.reasoning.value = data.reasoning_effort ?? "";
  } catch (error) {
    toast(`思考强度设置失败：${error.message}`, "error");
  }
}
