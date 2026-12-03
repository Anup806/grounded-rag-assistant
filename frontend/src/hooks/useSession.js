import { useCallback, useEffect, useState } from 'react';
import { createSession } from '../api/client';
import { createSessionManager } from './sessionManager';

const STORAGE_KEY = 'rag_session_id';

let sessionManager;
function getManager() {
  if (!sessionManager) sessionManager = createSessionManager(localStorage, createSession);
  return sessionManager;
}

/**
 * Tracks the active chat session_id in localStorage so a page refresh
 * doesn't lose the Redis-backed conversation.
 *
 * Trade-off worth knowing: localStorage survives refreshes but not
 * "clear browsing data", and it's readable by any JS on the page (XSS risk).
 * A production version with real auth would issue this as an httpOnly cookie instead.
 */
export function useSession() {
  const [sessionId, setSessionId] = useState(() => localStorage.getItem(STORAGE_KEY));
  const [sessionError, setSessionError] = useState(null);

  useEffect(() => {
    let active = true;
    getManager().getOrCreate().then((id) => { if (active) setSessionId(id); })
      .catch((err) => { if (active) setSessionError(err.message); });
    return () => { active = false; };
  }, []);

  const persistSession = useCallback((id) => {
    localStorage.setItem(STORAGE_KEY, id);
    setSessionId(id);
  }, []);

  const startNewSession = useCallback(() => {
    setSessionId(null);
    setSessionError(null);
    getManager().startNew().then(setSessionId).catch((err) => setSessionError(err.message));
  }, []);

  return { sessionId, persistSession, startNewSession, sessionError };
}
