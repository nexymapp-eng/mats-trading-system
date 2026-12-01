'use client';

import { useState } from 'react';

export default function LoginForm() {
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password }),
      });
      if (!res.ok) {
        let message = 'تعذر تسجيل الدخول';
        try {
          const body = await res.json();
          if (typeof body.detail === 'string') {
            message = body.detail;
          }
        } catch {
          // keep default message
        }
        setError(message);
        return;
      }
      window.location.href = '/';
    } catch {
      setError('تعذر الاتصال بالخادم');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="glass" style={{ width: '100%', maxWidth: 380, padding: 28, borderRadius: 16 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 20 }}>
        <div
          className="brand-mark"
          style={{ width: 42, height: 42, fontSize: 20 }}
        >
          M
        </div>
        <div>
          <div className="brand-name" style={{ fontSize: 18, fontWeight: 700 }}>
            MATS
          </div>
          <div className="brand-sub" style={{ fontSize: 12, color: 'var(--muted)' }}>
            نظام التداول متعدد الوكلاء — دخول المشغّل
          </div>
        </div>
      </div>

      <form onSubmit={handleSubmit}>
        <div className="field">
          <label style={{ display: 'block', fontSize: 12, color: 'var(--muted)', marginBottom: 6 }}>
            مفتاح API
          </label>
          <input
            className="input mono"
            type="password"
            autoComplete="current-password"
            placeholder="أدخل MATS_API_KEY"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoFocus
            disabled={loading}
          />
        </div>
        {error && (
          <div
            style={{
              fontSize: 12.5,
              color: '#ff6b6b',
              background: 'rgba(255,107,107,0.08)',
              border: '1px solid rgba(255,107,107,0.25)',
              borderRadius: 8,
              padding: '8px 10px',
              marginBottom: 12,
            }}
          >
            {error}
          </div>
        )}
        <button className="btn btn-primary" type="submit" disabled={loading} style={{ width: '100%' }}>
          {loading ? '...' : 'دخول'}
        </button>
      </form>

      <p style={{ fontSize: 11, color: 'var(--muted)', marginTop: 16, lineHeight: 1.6 }}>
        المفتاح يُحفظ في جلسة آمنة على الخادم (HttpOnly) ولا يُرسل إلى المتصفح في الحزم.
        إذا لم تتمكن من الدخول، تأكد من ضبط MATS_API_KEY على خادم اللوحة.
      </p>
    </div>
  );
}
