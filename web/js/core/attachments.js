/* 图片附件的纯函数工具：类型校验、data URL 构造与请求负载转换。
 *
 * 与 DOM 无关，便于在 node:test 里直接单测（见 web/tests/attachments.test.js）。
 */

export const MAX_IMAGES = 4;
export const MAX_SIDE = 1568; // 压缩后最长边（像素），兼顾清晰度与体积。
export const ALLOWED_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];

export function isAllowedType(type) {
  return ALLOWED_TYPES.includes(String(type || "").toLowerCase());
}

/* 把内存里的附件对象转成后端需要的 { media_type, data }。 */
export function toPayload(attachment) {
  return {
    media_type: attachment.media_type,
    data: attachment.data,
  };
}

export function toPayloads(list) {
  return (Array.isArray(list) ? list : []).map(toPayload);
}

/* 生成用于 <img> 预览 / 渲染的 data URL。 */
export function toDataUrl(attachment) {
  if (!attachment) {
    return "";
  }
  if (attachment.dataUrl) {
    return attachment.dataUrl;
  }
  if (!attachment.data || !attachment.media_type) {
    return "";
  }
  return `data:${attachment.media_type};base64,${attachment.data}`;
}

/* 把后端历史里的 { media_type, data } 还原成可渲染对象。 */
export function fromServer(attachment) {
  if (!attachment) {
    return null;
  }
  const media_type = attachment.media_type || "image/png";
  const data = attachment.data || "";
  return { media_type, data, dataUrl: toDataUrl({ media_type, data }) };
}

export function fromServerList(list) {
  return (Array.isArray(list) ? list : []).map(fromServer).filter(Boolean);
}
