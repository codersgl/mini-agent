/* 侧栏会话搜索：按标题或会话 ID 做大小写不敏感的匹配（纯函数）。 */

export function normalizeSessionQuery(query) {
  return String(query ?? "").trim().toLowerCase();
}

export function sessionMatchesQuery(session, query) {
  const needle = normalizeSessionQuery(query);
  if (!needle) {
    return true;
  }
  if (!session) {
    return false;
  }
  const title = String(session.title ?? "").toLowerCase();
  const id = String(session.session_id ?? "").toLowerCase();
  return title.includes(needle) || id.includes(needle);
}

export function filterSessionsByQuery(sessions, query) {
  const list = Array.isArray(sessions) ? sessions : [];
  if (!normalizeSessionQuery(query)) {
    return list.slice();
  }
  return list.filter((session) => sessionMatchesQuery(session, query));
}
