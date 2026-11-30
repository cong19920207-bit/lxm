export async function request(path, { method = 'GET', body, signal, token } = {}) {
  const headers = { Accept: 'application/json' };
  if (token) headers.Authorization = 'Bearer ' + token;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const res = await fetch('/api/daily-star/' + path, {
    method, headers, signal, body: body === undefined ? undefined : JSON.stringify(body), cache: 'no-store'
  });
  const reply = await res.json();
  if (!res.ok || reply.code !== 0) {
    const error = new Error(reply.message || '暂时无法读取，请重试');
    error.code = reply.code || res.status;
    error.data = reply.data;
    throw error;
  }
  return reply.data;
}

export async function updateEntry(root, signal) {
  const button = root.querySelector('[data-star-entry]');
  if (!button) return;
  try {
    const scope = await request('scope', { signal });
    button.disabled = !scope.enabled;
  } catch { button.disabled = true; }
}
