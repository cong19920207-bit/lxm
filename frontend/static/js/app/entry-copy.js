// Frozen UUIDs from v11a_entry_seed_001. Suppression follows IDs even after edits.
export const fallbackGroups = Object.freeze([
  ['3e927091-688a-4f8e-bf29-d4a734a4bb27', '又是雨点？', '哦，是你敲的呀。'],
  ['3dd0a044-d7f6-488f-99e4-8023af116c56', '你好。', '你好呀！'],
  ['fa1d0a88-59b4-4ed5-af37-19d9c9370314', '我在思考。', '好吧，在发呆。'],
  ['6bdbc875-7b3f-4572-ae27-f6bea51ceaf5', '请说暗号。', '刚才那一敲就算啦。'],
  ['979b7ca8-89a6-4e16-96d0-d56ddd702967', '想坐哪儿？', '窗边还有个空位。'],
  ['aa6d3499-afc4-4382-846c-5e6dc7b83de8', '有个小问题。', '云会恐高吗？'],
  ['a54d80eb-3ab3-4dbd-9708-92a15e17189a', '你在吗？', '啊，问晚了。'],
  ['21d711d0-e03f-41de-ae64-ec6640b04c71', '欢迎光临。', '哎，我又没开店。'],
  ['7b8e6e21-9513-4f1d-a38b-51b547ff2676', '未来有多远？', '大概就隔一块屏幕。'],
  ['95c51341-5230-464b-8f52-5b9e416de260', '想好开场白了。', '……刚才还记得。'],
  ['56f852b7-8fab-48ee-b6cc-6dceb76ab8a5', '我这边在下雨。', '你那边呢？'],
  ['6f28d37d-5273-48da-ab7a-f496a512ca94', '聊点什么呢？', '先坐会儿也行。'],
].map(([id, first_text, second_text]) => Object.freeze({id, first_text, second_text})));

const catalogKey = 'lxm_entry_catalog_v2';
const ttl = 24 * 60 * 60 * 1000;

function read(host, key) {
  try { return JSON.parse(host.localStorage.getItem(key)); } catch { return null; }
}
function write(host, key, value) {
  try { host.localStorage.setItem(key, JSON.stringify(value)); } catch { /* keep document state */ }
}

function validGroups(groups) {
  if (!Array.isArray(groups)) return false;
  const unique = new Set();
  const valid = (text, max) => typeof text === 'string' && text.trim() && Array.from(text).length <= max;
  for (const g of groups) {
    if (!g || typeof g.id !== 'string' || !g.id.trim() || unique.has(g.id) ||
        !valid(g.first_text, 8) || !valid(g.second_text, 10)) return false;
    unique.add(g.id);
  }
  return true;
}

// One fetch per document. A successful empty catalog is durable, including past expiry.
export function entryCatalog(host, onChange, now = Date.now) {
  let snapshot = read(host, catalogKey);
  if (!Number.isFinite(snapshot?.at) || !validGroups(snapshot.groups)) snapshot = null;
  const started = now();
  const groups = () => {
    if (!snapshot) return fallbackGroups;
    const age = now() - snapshot.at;
    if (age >= 0 && age < ttl) return snapshot.groups;
    const allowed = new Set(snapshot.groups.map(g => g.id));
    return fallbackGroups.filter(g => allowed.has(g.id));
  };

  async function refresh() {
    try {
      const response = await host.fetch('/api/app/entry-copy', {credentials: 'omit', cache: 'no-store'});
      if (!response.ok) return false;
      const body = await response.json();
      if (body?.code !== 0 || !validGroups(body.data?.groups)) return false;
      // A later document may already have learned about a withdrawal.
      const newer = read(host, catalogKey);
      if (newer?.started > started && Number.isFinite(newer.at) && validGroups(newer.groups)) {
        snapshot = newer;
      } else {
        snapshot = {started, at: now(), groups: body.data.groups};
        write(host, catalogKey, snapshot);
      }
    } catch { return false; }
    onChange?.();
    return true;
  }

  return {groups, updated: refresh()};
}

const roundKey = 'lxm_entry_round_v2';
const lastPlayedKey = 'lxm_entry_last_played_at_v2';
const autoInterval = 3 * 60 * 60 * 1000;

export function autoEntryDue(host, now = Date.now()) {
  const last = read(host, lastPlayedKey);
  return !Number.isFinite(last) || last <= 0 || last > now ||
    now - last >= autoInterval || new Date(last).toDateString() !== new Date(now).toDateString();
}

// Each document can start at most one performance. No reservation on download or tap.
export function entryRound(host, random = Math.random, now = Date.now) {
  let started = false;
  return function start(groups, play) {
    if (started || !groups.length) return false;
    const previous = read(host, roundKey);
    const used = new Set(Array.isArray(previous?.used) ? previous.used : []);
    let candidates = groups.filter(g => !used.has(g.id));
    if (!candidates.length) {
      used.clear();
      candidates = groups.length === 1 ? groups : groups.filter(g => g.id !== previous?.last);
    }
    const choice = Object.freeze({...candidates[Math.floor(random() * candidates.length)]});
    if (!play(choice)) return false;
    started = true;
    write(host, lastPlayedKey, now());
    used.add(choice.id);
    write(host, roundKey, {used: [...used], last: choice.id});
    return true;
  };
}
