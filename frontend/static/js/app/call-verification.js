// An original-request capability. No page, DOM, current-account token or new dial key.
// The existing create endpoint is the protocol's same-key lookup; never consume its ticket.
export function createCallVerification({ identity, attemptKey, apiBase = '', interactive = false, fetcher = (...args) => fetch(...args), now = () => Date.now() }) {
  let callId = null, payload = null, startedAt = null, inFlight = 0, evidence = null, allowConnectedEnd = false;
  // Shared only by audio owners of this attempt. An owner that receives a
  // terminal lookup refusal must also stop the page's next unknown-ID POST.
  let replay = {};
  const current = () => identity.current();
  const unknown = () => ({ status: 'unknown', callId });
  // These explicit failures occur after the server's same-key replay lookup and
  // before allocation. 401, banned, generic 4xx/5xx and missing bodies prove nothing.
  const preflightReasons = new Set(['browser_unsupported', 'microphone_denied', 'dial_cooldown', 'disabled',
    'maintenance', 'soft_stop', 'not_allowlisted', 'crisis_config_unavailable', 'quota_empty', 'provider_unavailable', 'user_busy']);
  function rejected(response, body) {
    if (current() && !callId && !response.ok && body.code === response.status &&
        ['idempotency_window_expired', 'IDEMPOTENCY_KEY_REUSED', 'idempotency_record_incomplete'].includes(body.data?.block_reason)) {
      replay.stopped = true;
      return false;
    }
    if (current() && !callId && response.status !== 401 && !response.ok && body.code === response.status && preflightReasons.has(body.data?.block_reason)) {
      evidence = { kind: 'not-created', reason: body.data.block_reason }; return true;
    }
    return false;
  }
  async function request(path, options = {}) {
    if (!current()) throw new Error('Original request identity expired');
    const response = await fetcher(apiBase + path, { ...options, cache: 'no-store', headers: identity.headers({ 'Content-Type': 'application/json', ...options.headers }) });
    const body = await response.json();
    if (!current()) throw new Error('Original request identity expired');
    return { response, body };
  }
  function bind(id) {
    if (!id) return;
    if ((callId && callId !== id) || (replay.callId && replay.callId !== id)) throw new Error('Original call ID cannot change');
    replay.callId = callId = id;
  }
  return Object.freeze({
    start(value, sharedReplay) {
      if (!payload) {
        if (sharedReplay) replay = sharedReplay;
        // Recreating the page's audio owner must not restart the dial window.
        startedAt = Object.hasOwn(value, 'dial_started_at_ms') ? value.dial_started_at_ms : now();
        if (!Number.isSafeInteger(startedAt) || startedAt < 0) throw new Error('Invalid original submission time');
        payload = JSON.stringify(value);
      } else if (payload !== JSON.stringify(value)) throw new Error('Original payload cannot change');
      inFlight++; evidence = null;
    },
    beginEnd() { inFlight++; },
    settle() { inFlight = Math.max(0, inFlight - 1); },
    rejected,
    bind,
    authorizeEnd() { allowConnectedEnd = true; },
    ended(id) { if (!current()) return; bind(id); evidence = { kind: 'end', callId: id, cleanup_pending: false }; },
    async verify({ recover = false } = {}) {
      if (startedAt === null) return { status: 'complete', evidence: { kind: 'not-created' } };
      if (evidence) return { status: 'complete', callId, evidence };
      // Interactive calls already have a request owner. Local track/context
      // completions can consume proof but must not issue another POST.
      if (!current() || inFlight || (interactive && !recover)) return unknown();
      try {
        if (replay.callId) bind(replay.callId);
        if (!callId) {
          // The server expires replay records after 24h. Never recreate an expired attempt.
          const elapsed = now() - startedAt;
          if (!Number.isSafeInteger(elapsed) || elapsed < 0 || elapsed >= 24 * 60 * 60 * 1000) replay.stopped = true;
          if (replay.stopped) return unknown();
          const result = await request('/api/voice/calls', { method: 'POST', headers: { 'Idempotency-Key': attemptKey }, body: payload });
          if (rejected(result.response, result.body)) return { status: 'complete', evidence };
          if (!result.response.ok || result.body.code !== 0 || !result.body.data?.call_id) return unknown();
          bind(result.body.data.call_id);
        }
        const result = await request('/api/voice/calls/' + encodeURIComponent(callId) + '/end' + (allowConnectedEnd ? '' : '?only_if_unconnected=true'), { method: 'POST' });
        if (!result.response.ok || result.body.code !== 0 || result.body.data?.cleanup_pending !== false) return unknown();
        evidence = { kind: 'end', callId, cleanup_pending: false };
        return { status: 'complete', callId, evidence };
      } catch (_) { return unknown(); }
    },
  });
}
