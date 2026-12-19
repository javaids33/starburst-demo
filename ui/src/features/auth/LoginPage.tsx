import { useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../shell/api';
import { PageHeader } from '../../shell/components';
import { errorMessage } from '../../shell/components/basic';

export default function LoginPage() {
  const [user, setUser] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();
  const qc = useQueryClient();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.post('/auth/login', { user: user.trim(), password });
      await qc.invalidateQueries();
      navigate('/', { replace: true });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ maxWidth: 360 }}>
      <PageHeader title="Sign in" subtitle="Log in with your Trino Console account" />
      <form onSubmit={submit}>
        <label>
          User
          <input className="sk-input" value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username" required />
        </label>
        <label>
          Password
          <input
            className="sk-input"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            required
          />
        </label>
        {error && <div role="alert" className="sk-note">{error}</div>}
        <button type="submit" className="sk-btn sk-btn-primary" disabled={busy || !user.trim() || !password}>
          Sign in
        </button>
      </form>
    </div>
  );
}
