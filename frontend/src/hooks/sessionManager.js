/** Coordinates anonymous-session initialization across mounts and retries. */
export function createSessionManager(storage, requestSession) {
  let initialization = null;
  let generation = 0;

  function getOrCreate() {
    const saved = storage.getItem('rag_session_id');
    if (saved) return Promise.resolve(saved);
    if (initialization) return initialization;

    const requestGeneration = generation;
    let idempotencyKey = storage.getItem('rag_session_init_key');
    if (!idempotencyKey) {
      idempotencyKey = globalThis.crypto.randomUUID();
      storage.setItem('rag_session_init_key', idempotencyKey);
    }
    let request;
    request = Promise.resolve(requestSession(idempotencyKey)).then(({ session_id }) => {
      if (requestGeneration !== generation) return getOrCreate();
      const existing = storage.getItem('rag_session_id');
      if (existing) {
        storage.removeItem('rag_session_init_key');
        return existing;
      }
      storage.setItem('rag_session_id', session_id);
      storage.removeItem('rag_session_init_key');
      return session_id;
    }).finally(() => {
      if (initialization === request) initialization = null;
    });
    initialization = request;
    return request;
  }

  function startNew() {
    generation += 1;
    storage.removeItem('rag_session_id');
    storage.removeItem('rag_session_init_key');
    initialization = null;
    return getOrCreate();
  }

  return { getOrCreate, startNew };
}
