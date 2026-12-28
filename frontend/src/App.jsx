import { useState } from 'react';
import UploadPanel from './components/UploadPanel';
import ChatPanel from './components/ChatPanel';
import BookingsPanel from './components/BookingsPanel';
import ConnectionStatus from './components/ConnectionStatus';
import { useSession } from './hooks/useSession';

const TABS = [
  { id: 'chat', label: 'Chat' },
  { id: 'upload', label: 'Upload' },
  { id: 'bookings', label: 'My appointment' },
];

export default function App() {
  const [tab, setTab] = useState('chat');
  const { sessionId, persistSession, startNewSession, sessionError } = useSession();

  return (
    <main className="page-shell">
      <section className="hero hero-compact">
        <div className="eyebrow-row">
          <div className="eyebrow">Grounded RAG Assistant</div>
          <ConnectionStatus />
        </div>
        <h1>RAG Console</h1>
        <p>
          Upload documents and chat with the RAG assistant. Documents and appointments
          belong to this anonymous conversation.
        </p>
      </section>

      <nav className="tab-row">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            className={`tab-button ${tab === t.id ? 'active' : ''}`}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      {sessionError && <p className="error-text">Could not start an anonymous conversation: {sessionError}</p>}

      {!sessionId && !sessionError && <p className="empty-state">Starting anonymous conversation…</p>}
      {sessionId && tab === 'chat' && <ChatPanel sessionId={sessionId} onSessionChange={persistSession} onNewSession={startNewSession} />}
      {sessionId && tab === 'upload' && <UploadPanel sessionId={sessionId} />}
      {sessionId && tab === 'bookings' && <BookingsPanel sessionId={sessionId} />}
    </main>
  );
}
