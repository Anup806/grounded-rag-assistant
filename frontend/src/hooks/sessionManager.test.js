import test from 'node:test';
import assert from 'node:assert/strict';
import { createSessionManager } from './sessionManager.js';

function memoryStorage() {
  const values = new Map();
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key),
  };
}

test('concurrent initialization shares one backend-created session and refresh reuses it', async () => {
  const storage = memoryStorage();
  let requests = 0;
  const manager = createSessionManager(storage, async () => {
    requests += 1;
    await Promise.resolve();
    return { session_id: 'opaque-session-a' };
  });
  const [first, strictModeReplay] = await Promise.all([manager.getOrCreate(), manager.getOrCreate()]);
  assert.equal(first, strictModeReplay);
  assert.equal(requests, 1);
  assert.equal(await manager.getOrCreate(), first);
  assert.equal(requests, 1);
});

test('starting a new conversation rotates the persisted session', async () => {
  const storage = memoryStorage();
  let counter = 0;
  const manager = createSessionManager(storage, async () => ({ session_id: `opaque-session-${++counter}` }));
  const first = await manager.getOrCreate();
  const second = await manager.startNew();
  assert.notEqual(first, second);
  assert.equal(storage.getItem('rag_session_id'), second);
  assert.equal(await manager.getOrCreate(), second);
});

test('rotation wins over an initialization already in flight', async () => {
  const storage = memoryStorage();
  let resolveFirst;
  let counter = 0;
  const manager = createSessionManager(storage, () => {
    counter += 1;
    if (counter === 1) return new Promise((resolve) => { resolveFirst = resolve; });
    return Promise.resolve({ session_id: 'rotated-session' });
  });
  const initial = manager.getOrCreate();
  const rotated = await manager.startNew();
  resolveFirst({ session_id: 'stale-session' });
  assert.equal(rotated, 'rotated-session');
  assert.equal(await initial, 'rotated-session');
  assert.equal(storage.getItem('rag_session_id'), 'rotated-session');
});

test('failed request retries with the same idempotency key', async () => {
  const storage = memoryStorage();
  const keys = [];
  let attempts = 0;
  const manager = createSessionManager(storage, async (key) => {
    keys.push(key);
    attempts += 1;
    if (attempts === 1) throw new Error('temporary network failure');
    return { session_id: 'session-after-retry' };
  });
  await assert.rejects(manager.getOrCreate());
  assert.equal(await manager.getOrCreate(), 'session-after-retry');
  assert.equal(keys[0], keys[1]);
});
