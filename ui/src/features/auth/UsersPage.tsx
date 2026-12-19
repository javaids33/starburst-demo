import { useState, type FormEvent } from 'react';
import { api } from '../../shell/api';
import { Column, ConfirmDialog, DataTable, ErrorState, Modal, PageHeader, Spinner } from '../../shell/components';
import { ROLES, useUsers, useWrite, type AuthUser } from './model';

export default function UsersPage() {
  const users = useUsers();
  const [editing, setEditing] = useState<AuthUser | 'new' | null>(null);
  const [deleting, setDeleting] = useState<AuthUser | null>(null);
  const del = useWrite((name: string) => api.del(`/auth/users/${encodeURIComponent(name)}`), 'User deleted');
  const toggle = useWrite(
    (u: AuthUser) => api.patch(`/auth/users/${encodeURIComponent(u.user_name)}`, { disabled: !u.disabled }),
    'User updated',
  );

  const columns: Column<AuthUser>[] = [
    { key: 'user_name', label: 'User' },
    { key: 'roles', label: 'Roles', render: (v) => (Array.isArray(v) ? v.join(', ') : '') },
    { key: 'disabled', label: 'Status', render: (v) => (v ? 'disabled' : 'active') },
    { key: 'created_at', label: 'Created' },
    {
      key: 'user_name',
      label: '',
      render: (_v, u) => (
        <span>
          <button type="button" className="sk-btn" onClick={() => setEditing(u)}>Edit</button>{' '}
          <button type="button" className="sk-btn" onClick={() => toggle.mutate(u)}>
            {u.disabled ? 'Enable' : 'Disable'}
          </button>{' '}
          <button type="button" className="sk-btn" onClick={() => setDeleting(u)}>Delete</button>
        </span>
      ),
    },
  ];

  return (
    <div>
      <PageHeader
        title="Users"
        subtitle="Local accounts for auth_mode=session"
        actions={
          <button type="button" className="sk-btn sk-btn-primary" onClick={() => setEditing('new')}>
            New user
          </button>
        }
      />
      {users.isLoading && <Spinner label="Loading users" />}
      {users.error && <ErrorState error={users.error} onRetry={() => void users.refetch()} />}
      {users.data && <DataTable columns={columns} rows={users.data.items} height={420} emptyText="No users" />}
      {editing && <UserForm user={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
      <ConfirmDialog
        open={!!deleting}
        title="Delete user"
        body={`Delete ${deleting?.user_name ?? ''} and end their sessions?`}
        confirmText="Delete"
        danger
        onCancel={() => setDeleting(null)}
        onConfirm={() => {
          if (deleting) del.mutate(deleting.user_name);
          setDeleting(null);
        }}
      />
    </div>
  );
}

function UserForm({ user, onClose }: { user: AuthUser | null; onClose: () => void }) {
  const [name, setName] = useState(user?.user_name ?? '');
  const [password, setPassword] = useState('');
  const [admin, setAdmin] = useState(user?.roles.includes('admin') ?? false);
  const roles = admin ? [...ROLES] : ['user'];

  const save = useWrite(
    () =>
      user
        ? api.patch(`/auth/users/${encodeURIComponent(user.user_name)}`, {
            roles,
            ...(password ? { password } : {}),
          })
        : api.post('/auth/users', { user_name: name.trim(), password, roles }),
    user ? 'User updated' : 'User created',
  );
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(undefined, { onSuccess: onClose });
  };
  const valid = (user || name.trim()) && (user ? password === '' || password.length >= 8 : password.length >= 8);

  return (
    <Modal
      open
      onClose={onClose}
      title={user ? `Edit ${user.user_name}` : 'New user'}
      footer={
        <button type="submit" form="user-form" className="sk-btn sk-btn-primary" disabled={!valid || save.isPending}>
          Save
        </button>
      }
    >
      <form id="user-form" onSubmit={submit}>
        {!user && (
          <label>
            User name
            <input className="sk-input" value={name} onChange={(e) => setName(e.target.value)} required />
          </label>
        )}
        <label>
          {user ? 'New password (leave blank to keep)' : 'Password (min 8 characters)'}
          <input
            className="sk-input"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="new-password"
          />
        </label>
        <label>
          <input type="checkbox" checked={admin} onChange={(e) => setAdmin(e.target.checked)} /> Administrator
        </label>
      </form>
    </Modal>
  );
}
