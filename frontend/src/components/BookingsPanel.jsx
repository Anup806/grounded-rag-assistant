import { useCallback, useEffect, useState } from 'react';
import { getBookings } from '../api/client';

export default function BookingsPanel({ sessionId }) {
  const [booking, setBooking] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const load = useCallback(() => {
    setLoading(true);
    getBookings(sessionId)
      .then((data) => setBooking(data.booking))
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, [sessionId]);

  useEffect(() => { load(); }, [load]);

  return (
    <section className="panel">
      <div className="panel-header">
        <h2>Appointment Bookings</h2>
        <button type="button" onClick={load}>Refresh</button>
      </div>

      {loading && <p className="empty-state">Loading…</p>}
      {error && <p className="error-text">{error}</p>}
      {!loading && !booking && <p className="empty-state">No appointment for this conversation.</p>}
      {booking && <div className="booking-row"><strong>{booking.name}</strong><span>{booking.date} · {booking.time}</span></div>}
    </section>
  );
}
