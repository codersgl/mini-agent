/* localStorage 读写：隐私模式下不可用时静默降级。 */

export function readStorage(key) {
  try {
    return window.localStorage.getItem(key);
  } catch (_) {
    return null;
  }
}

export function writeStorage(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch (_) {
    // Storage can be unavailable in private modes; the UI still works.
  }
}

export function removeStorage(key) {
  try {
    window.localStorage.removeItem(key);
  } catch (_) {
    // Storage can be unavailable in private modes; the UI still works.
  }
}
