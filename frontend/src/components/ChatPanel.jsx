import { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import rehypeRaw from 'rehype-raw';
import rehypeSanitize from 'rehype-sanitize';
import remarkGfm from 'remark-gfm';
import { sendMessage, getHistory, clearHistory } from '../api/client';

export default function ChatPanel({ sessionId, onSessionChange, onNewSession }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [error, setError] = useState(null);
  const [lastBooking, setLastBooking] = useState(null);
  const bottomRef = useRef(null);
  const historyRequestId = useRef(0);

  // Rehydrate history if a session already exists (e.g. after a page refresh)
  useEffect(() => {
    if (!sessionId) return;
    const requestId = ++historyRequestId.current;
    setMessages([]);
    setLastBooking(null);
    getHistory(sessionId)
      .then((data) => {
        if (requestId === historyRequestId.current) setMessages(data.history);
      })
      .catch((err) => {
        if (requestId === historyRequestId.current) setError(err.message);
      });
    return () => {
      historyRequestId.current += 1;
    };
  }, [sessionId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  async function handleSend(e) {
    e.preventDefault();
    const text = input.trim();
    if (!text || loading || clearing) return;

    // Optimistic UI: show the user's message immediately, don't wait for the round trip
    const optimisticIndex = messages.length;
    setMessages((prev) => [...prev, { role: 'user', content: text, failed: false }]);
    setInput('');
    setLoading(true);
    setError(null);

    try {
      const data = await sendMessage(sessionId, text);
      setMessages((prev) => [
        ...prev,
        { role: 'assistant', content: data.response, sources: data.sources || [] },
      ]);
      if (!sessionId) onSessionChange(data.session_id); // first message: capture the new session
      if (data.booking) setLastBooking(data.booking);
    } catch (err) {
      setError(err.message);
      // Mark the optimistic message as failed instead of silently leaving it as "sent"
      setMessages((prev) =>
        prev.map((m, i) => (i === optimisticIndex ? { ...m, failed: true } : m)),
      );
    } finally {
      setLoading(false);
    }
  }

  function handleNewConversation() {
    onNewSession();
    setMessages([]);
    setLastBooking(null);
  }

  async function handleClearChat() {
    if (loading || clearing) return;

    setClearing(true);
    setError(null);
    try {
      await clearHistory(sessionId);
      historyRequestId.current += 1;
      setMessages([]);
      setLastBooking(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setClearing(false);
    }
  }

  return (
    <section className="panel chat-panel">
      <div className="panel-header">
        <h2>Conversational RAG</h2>
        <div className="panel-header-actions">
          <span className="session-pill">Session ID: {sessionId}</span>
          <button type="button" onClick={handleClearChat} disabled={loading || clearing}>
            {clearing ? 'Clearing…' : 'Clear chat'}
          </button>
          <button type="button" onClick={handleNewConversation} disabled={loading || clearing}>
            New conversation
          </button>
        </div>
      </div>

      {lastBooking && (
        <div className="booking-banner">
          Appointment confirmed — {lastBooking.name} on {lastBooking.date} at {lastBooking.time}
        </div>
      )}

      <div className="message-list">
        {messages.length === 0 && !loading && !clearing && (
          <p className="empty-state">
            Ask a question about an uploaded document, or try: "book an appointment, name John,
            email john@x.com, date 2026-07-20, time 3pm".
          </p>
        )}
        {messages.map((msg, idx) => (
          <div key={idx} className={`message message-${msg.role} ${msg.failed ? 'message-failed' : ''}`}>
            <span className="message-role">{msg.failed ? `${msg.role} · failed to send` : msg.role}</span>
            {msg.role === 'assistant' ? (
              <div className="message-content markdown-content">
                <ReactMarkdown
                  remarkPlugins={[remarkGfm]}
                  rehypePlugins={[rehypeRaw, rehypeSanitize]}
                >
                  {msg.content}
                </ReactMarkdown>
              </div>
            ) : (
              <p className="message-content">{msg.content}</p>
            )}
            {/* Redis-backed history reloaded after a refresh has no sources attached
                (see memory.py — only role/content are persisted), so this only
                ever appears for replies received in the current browser session. */}
            {msg.role === 'assistant' && msg.sources?.length > 0 && (
              <div className="sources-row">
                {msg.sources.map((s) => (
                  <span
                    key={s.filename}
                    className="source-chip"
                    title={`${s.snippet} (similarity ${Math.round(s.score * 100)}%)`}
                  >
                    {s.filename}
                  </span>
                ))}
              </div>
            )}
          </div>
        ))}
        {loading && <div className="message message-assistant message-pending">Thinking…</div>}
        <div ref={bottomRef} />
      </div>

      {error && <p className="error-text">{error}</p>}

      <form className="chat-input-row" onSubmit={handleSend}>
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Type a message…"
          disabled={loading || clearing}
        />
        <button type="submit" disabled={loading || clearing || !input.trim()}>Send</button>
      </form>
    </section>
  );
}
