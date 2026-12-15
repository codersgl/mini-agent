/* 设置页：模型、外观主题、思考强度、发送方式与上下文窗口信息。
 *
 * 以主内容区内的独立视图呈现（非模态，侧栏仍可用），带返回按钮与 Esc 关闭。
 * 各偏好都直接复用既有模块（theme / reasoning）与 localStorage，保证与输入区
 * 上的快捷控件状态一致。模型切换通过 PATCH /sessions/{id}/settings 下发。
 */

import { api } from "../core/api.js";
import { REASONING_OPTIONS, STORAGE_KEYS } from "../core/config.js";
import { els } from "../core/dom.js";
import { SEND_MODES, normalizeSendMode } from "../core/sendMode.js";
import { state } from "../core/state.js";
import { readStorage, writeStorage } from "../core/storage.js";
import { THEME_MODES } from "../core/themeMode.js";
import { formatTokens } from "../core/utils.js";
import { refreshContextUsage } from "./context.js";
import { getStoredReasoningValue, setReasoningValue } from "./reasoning.js";
import { closeSidebar } from "./sidebar.js";
import { applyTheme, currentThemeMode } from "./theme.js";

let lastFocused = null;

export function initSettings() {
  if (!els.settingsView) {
    return;
  }

  buildSegments(els.settingsTheme, THEME_MODES, "theme-mode");
  buildSegments(els.settingsSend, SEND_MODES, "send-mode");
  buildReasoningOptions();

  els.openSettings?.addEventListener("click", () => {
    // 移动端侧栏盖着主区：先收起侧栏，设置页才看得见。
    closeSidebar();
    openSettings();
  });
  els.settingsBack?.addEventListener("click", closeSettings);

  // 非模态：主区变设置页时，侧栏仍可用；Esc 返回对话。
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && isSettingsOpen()) {
      closeSettings();
    }
  });

  els.settingsTheme?.addEventListener("click", (event) => {
    const option = event.target.closest("[data-theme-mode]");
    if (!option) {
      return;
    }
    applyTheme(option.dataset.themeMode);
    syncThemeSelection();
  });

  els.settingsSend?.addEventListener("click", (event) => {
    const option = event.target.closest("[data-send-mode]");
    if (!option) {
      return;
    }
    writeStorage(STORAGE_KEYS.sendMode, option.dataset.sendMode);
    syncSendSelection();
  });

  els.settingsReasoning?.addEventListener("change", () => {
    setReasoningValue(els.settingsReasoning.value);
  });

  els.settingsApplyModel?.addEventListener("click", applyModel);
  els.settingsModel?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      applyModel();
    }
  });
  els.settingsProvider?.addEventListener("change", () => {
    setModelStatus("");
  });
}

export function isSettingsOpen() {
  return Boolean(els.settingsView) && !els.settingsView.hidden;
}

export function openSettings() {
  if (!els.settingsView) {
    return;
  }
  lastFocused = document.activeElement;
  els.settingsView.hidden = false;
  setChatInert(true);

  syncThemeSelection();
  syncSendSelection();
  syncReasoningSelection();
  resetModelSection();
  renderContextWindow(null);
  loadSessionSettings();

  els.settingsBack?.focus();
}

export function closeSettings() {
  if (!els.settingsView) {
    return;
  }
  els.settingsView.hidden = true;
  setChatInert(false);
  const target = lastFocused;
  lastFocused = null;
  if (!target) {
    return;
  }
  // 焦点回到打开设置的地方；它若已不在屏幕上（移动端侧栏收起后的设置按钮），回到输入框。
  const rect = target.getBoundingClientRect?.();
  const onScreen =
    rect && rect.width > 0 && rect.right > 0 && rect.left < window.innerWidth;
  (onScreen ? target : els.input)?.focus?.();
}

/* 设置页覆盖主区时，把对话区设为 inert，避免键盘/读屏仍聚焦到被遮住的内容。 */
function setChatInert(on) {
  for (const el of [els.chatHeader, els.messages, els.composerWrap]) {
    if (!el) {
      continue;
    }
    if (on) {
      el.setAttribute("inert", "");
      el.setAttribute("aria-hidden", "true");
    } else {
      el.removeAttribute("inert");
      el.removeAttribute("aria-hidden");
    }
  }
}

function buildSegments(container, options, dataAttr) {
  if (!container) {
    return;
  }
  container.replaceChildren(
    ...options.map((option) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "segmented-option";
      button.setAttribute(`data-${dataAttr}`, option.value);
      button.textContent = option.label;
      if (option.hint) {
        button.title = option.hint;
      }
      return button;
    }),
  );
}

function buildReasoningOptions() {
  if (!els.settingsReasoning) {
    return;
  }
  els.settingsReasoning.replaceChildren(
    ...REASONING_OPTIONS.map((option) => {
      const item = document.createElement("option");
      item.value = option.value;
      item.textContent = option.label;
      return item;
    }),
  );
}

function syncThemeSelection() {
  const active = currentThemeMode();
  for (const button of els.settingsTheme?.querySelectorAll("[data-theme-mode]") ??
    []) {
    const selected = button.dataset.themeMode === active;
    button.classList.toggle("is-active", selected);
    button.setAttribute("aria-pressed", selected ? "true" : "false");
  }
}

function syncSendSelection() {
  const active = normalizeSendMode(readStorage(STORAGE_KEYS.sendMode));
  for (const button of els.settingsSend?.querySelectorAll("[data-send-mode]") ??
    []) {
    const selected = button.dataset.sendMode === active;
    button.classList.toggle("is-active", selected);
    button.setAttribute("aria-pressed", selected ? "true" : "false");
  }
}

function syncReasoningSelection() {
  if (els.settingsReasoning) {
    els.settingsReasoning.value = getStoredReasoningValue();
  }
}

async function loadSessionSettings() {
  if (!state.sessionId) {
    renderContextWindow(null);
    return;
  }
  try {
    const response = await api(
      `/sessions/${encodeURIComponent(state.sessionId)}/settings`,
    );
    const data = await response.json();
    applySessionSettings(data);
  } catch (error) {
    console.debug("无法读取会话设置", error);
    renderContextWindow(null);
  }
}

function applySessionSettings(data) {
  if (!data || typeof data !== "object") {
    return;
  }
  renderProviders(data.available_providers || [], data.provider || "");
  if (els.settingsModel) {
    els.settingsModel.value = data.model || "";
  }
  renderContextWindow(data.context_window);
}

function renderProviders(providers, activeName) {
  if (!els.settingsProvider) {
    return;
  }
  const list = Array.isArray(providers) ? providers : [];
  els.settingsProvider.replaceChildren(
    ...list.map((provider) => {
      const option = document.createElement("option");
      option.value = provider.name;
      option.textContent = provider.has_key
        ? provider.name
        : `${provider.name}（缺少密钥）`;
      if (provider.has_key === false) {
        option.disabled = true;
      }
      if (provider.base_url) {
        option.title = provider.base_url;
      }
      return option;
    }),
  );
  if (activeName) {
    els.settingsProvider.value = activeName;
  }
}

function resetModelSection() {
  els.settingsProvider?.replaceChildren();
  if (els.settingsModel) {
    els.settingsModel.value = "";
  }
  setModelStatus("");
}

function setModelStatus(text, isError = false) {
  if (!els.settingsModelStatus) {
    return;
  }
  els.settingsModelStatus.textContent = text || "";
  els.settingsModelStatus.classList.toggle("is-error", Boolean(text) && isError);
}

async function applyModel() {
  if (!els.settingsProvider || !els.settingsModel) {
    return;
  }
  const provider = els.settingsProvider.value;
  const model = els.settingsModel.value.trim();
  if (!provider) {
    setModelStatus("请选择 provider", true);
    return;
  }
  if (!model) {
    setModelStatus("请填写模型名称", true);
    return;
  }
  if (!state.sessionId) {
    setModelStatus("当前没有会话", true);
    return;
  }

  if (els.settingsApplyModel) {
    els.settingsApplyModel.disabled = true;
  }
  setModelStatus("正在切换…");
  try {
    const response = await api(
      `/sessions/${encodeURIComponent(state.sessionId)}/settings`,
      {
        method: "PATCH",
        body: JSON.stringify({ provider, model }),
      },
    );
    const data = await response.json();
    applySessionSettings(data);
    writeStoredModel({ provider: data.provider, model: data.model });
    setModelStatus("已切换");
    await refreshContextUsage();
  } catch (error) {
    setModelStatus(`切换失败：${error.message}`, true);
  } finally {
    if (els.settingsApplyModel) {
      els.settingsApplyModel.disabled = false;
    }
  }
}

/* 记住/读取用户的模型选择，切换会话时回放（与思考强度策略一致）。 */
function readStoredModel() {
  const raw = readStorage(STORAGE_KEYS.model);
  if (!raw) {
    return null;
  }
  try {
    const value = JSON.parse(raw);
    if (value && value.provider && value.model) {
      return { provider: String(value.provider), model: String(value.model) };
    }
  } catch (_) {
    // 非法 JSON 视为未设置。
  }
  return null;
}

function writeStoredModel(preference) {
  if (!preference || !preference.provider || !preference.model) {
    return;
  }
  writeStorage(
    STORAGE_KEYS.model,
    JSON.stringify({ provider: preference.provider, model: preference.model }),
  );
}

/* 会话就绪后，把记住的模型选择同步到该会话（当前已是同一模型则跳过）。 */
export async function syncModel() {
  const stored = readStoredModel();
  if (!stored || !state.sessionId) {
    return;
  }
  const path = `/sessions/${encodeURIComponent(state.sessionId)}/settings`;
  try {
    const current = await (await api(path)).json();
    if (current.provider === stored.provider && current.model === stored.model) {
      return;
    }
    await api(path, { method: "PATCH", body: JSON.stringify(stored) });
  } catch (error) {
    console.debug("无法恢复模型设置", error);
  }
}

function renderContextWindow(limit) {
  if (!els.settingsContextWindow) {
    return;
  }
  const value = Number(limit);
  els.settingsContextWindow.textContent =
    Number.isFinite(value) && value > 0 ? `${formatTokens(value)} tokens` : "—";
}
