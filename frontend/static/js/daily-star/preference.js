import { request } from './scope.js';
import { readToken, signs } from './view.js';

const localKey = 'daily-star:preferred-sign';
const sessionKey = 'daily-star:guest-sign'; // Also used by clients before persistent choices.
const overrideKey = 'daily-star:choice-override';
let transient;

export const isSign = value => Object.hasOwn(signs, value);

function read(store, key) {
  try { return window[store].getItem(key); } catch { return null; }
}

function write(store, key, value) {
  try {
    if (value == null) window[store].removeItem(key);
    else window[store].setItem(key, value);
    return true;
  } catch { return false; }
}

export function guestSign() {
  if (transient !== undefined) return transient;
  const override = read('sessionStorage', overrideKey);
  if (override === 'date') return null;
  if (isSign(override)) return override;
  const local = read('localStorage', localKey);
  if (isSign(local)) return local;
  const legacy = read('sessionStorage', sessionKey);
  return isSign(legacy) ? legacy : null;
}

export function selectGuestSign(sign) {
  if (sign !== null && !isSign(sign)) return;
  const previous = guestSign();
  const persisted = write('localStorage', localKey, sign);
  write('sessionStorage', sessionKey, null);
  const sessionSaved = write('sessionStorage', overrideKey, persisted ? null : sign || 'date');
  transient = sessionSaved ? undefined : sign;
  if (sign && previous !== sign) void window.LxmVisitor?.signal('star_guest_pick', null);
}

export const preferenceChanged = key => !key || key === localKey;

export async function readAccount(path, {signal, current, onUnauthorized}) {
  const options = {signal, isCurrent:current, authPolicy:'silent-visitor', onUnauthorized};
  const auth = window.AppShell?.services.auth;
  if (!auth) {
    // Standalone star reads and writes use the same origin, including development gateways.
    try {
      const value = await request(path, {signal, token:readToken()});
      if (!current()) throw new DOMException('身份已更新', 'AbortError');
      return value;
    } catch (error) {
      if (error.status === 401 && current()) await window.handleUnauthorized(options);
      throw error;
    }
  }
  const result = await auth.request('GET', '/api/daily-star/' + path, null, options);
  if (!current()) throw new DOMException('身份已更新', 'AbortError');
  if (result.code !== 0 || !result.data) throw new Error(result.message || '账号信息暂时未加载');
  return result.data;
}
