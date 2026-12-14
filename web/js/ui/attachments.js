/* 待发送图片附件：粘贴捕获、压缩、缩略图预览与生命周期管理。
 *
 * 附件是「当前这一条要发送的消息」的临时状态，不进入文本草稿。切换/新建会话
 * 时会清空，避免把为某个会话准备的图片误发到另一个会话。
 */

import { MAX_IMAGES, MAX_SIDE, isAllowedType } from "../core/attachments.js";
import { els } from "../core/dom.js";
import { toast } from "./toast.js";

/** @type {Array<{id:string, media_type:string, data:string, dataUrl:string, name:string}>} */
let pending = [];

export function getPending() {
  return pending.slice();
}

export function clearPending() {
  if (pending.length === 0) {
    return;
  }
  pending = [];
  render();
}

export function initAttachments() {
  render();
}

/* 从 paste 事件里提取图片文件；有图片则阻止默认的文本粘贴。 */
export function hasImages(event) {
  const items = event.clipboardData?.items;
  if (!items) {
    return false;
  }
  for (const item of items) {
    if (item.kind === "file" && String(item.type).startsWith("image/")) {
      return true;
    }
  }
  return false;
}

export async function addFromClipboard(event, { disabled = false } = {}) {
  const items = event.clipboardData?.items;
  if (!items) {
    return false;
  }
  const files = [];
  for (const item of items) {
    if (item.kind === "file" && String(item.type).startsWith("image/")) {
      const file = item.getAsFile();
      if (file) {
        files.push(file);
      }
    }
  }
  if (files.length === 0) {
    return false;
  }
  event.preventDefault();
  if (disabled) {
    toast("正在生成回复，暂不能追加图片", "info");
    return true;
  }
  await addFiles(files);
  return true;
}

export async function addFiles(files) {
  for (const file of files) {
    if (!isAllowedType(file.type)) {
      toast("仅支持 PNG / JPEG / GIF / WebP 图片", "error");
      continue;
    }
    if (pending.length >= MAX_IMAGES) {
      toast(`最多添加 ${MAX_IMAGES} 张图片`, "error");
      break;
    }
    try {
      pending.push(await prepareImage(file));
    } catch (error) {
      toast(`无法读取图片：${error.message}`, "error");
    }
  }
  render();
}

async function prepareImage(file) {
  const originalUrl = await readAsDataURL(file);
  const type = String(file.type || "image/png").toLowerCase();

  // GIF 可能是动图：跳过 canvas 重编码，直接保留原图。
  if (type === "image/gif") {
    return {
      id: newId(),
      media_type: type,
      data: dataUrlToBase64(originalUrl),
      dataUrl: originalUrl,
      name: file.name || "image.gif",
    };
  }

  const image = await loadImage(originalUrl);
  const scale = Math.min(1, MAX_SIDE / Math.max(image.width, image.height || 1));
  const width = Math.max(1, Math.round(image.width * scale));
  const height = Math.max(1, Math.round(image.height * scale));

  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(image, 0, 0, width, height);

  const outputType = "image/jpeg";
  const dataUrl = canvas.toDataURL(outputType, 0.82);
  return {
    id: newId(),
    media_type: outputType,
    data: dataUrlToBase64(dataUrl),
    dataUrl,
    name: file.name || "image.jpg",
  };
}

function render() {
  const box = els.attachments;
  if (!box) {
    return;
  }
  box.replaceChildren();
  box.hidden = pending.length === 0;
  for (const attachment of pending) {
    const item = document.createElement("div");
    item.className = "attachment";

    const img = document.createElement("img");
    img.src = attachment.dataUrl;
    img.alt = attachment.name || "图片预览";
    img.draggable = false;

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "attachment-remove";
    remove.setAttribute("aria-label", "移除图片");
    remove.title = "移除图片";
    remove.textContent = "×";
    remove.addEventListener("click", () => {
      pending = pending.filter((entry) => entry !== attachment);
      render();
    });

    item.append(img, remove);
    box.append(item);
  }
}

function readAsDataURL(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(reader.error || new Error("读取失败"));
    reader.readAsDataURL(file);
  });
}

function loadImage(src) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("图片解码失败"));
    image.src = src;
  });
}

function dataUrlToBase64(dataUrl) {
  const comma = dataUrl.indexOf(",");
  return comma >= 0 ? dataUrl.slice(comma + 1) : dataUrl;
}

function newId() {
  if (globalThis.crypto?.randomUUID) {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}
