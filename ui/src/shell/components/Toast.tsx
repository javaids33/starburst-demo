import { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';

export type ToastKind = 'info' | 'success' | 'warn' | 'error';
export interface ToastItem {
  id: number;
  message: string;
  kind: ToastKind;
}

let items: ToastItem[] = [];
let nextId = 1;
let hosts = 0;
let autoHostMounted = false;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

export function dismissToast(id: number) {
  items = items.filter((t) => t.id !== id);
  emit();
}

function ensureHost() {
  if (hosts > 0 || autoHostMounted || typeof document === 'undefined') return;
  autoHostMounted = true;
  const el = document.createElement('div');
  document.body.appendChild(el);
  createRoot(el).render(<ToastHost />);
}

/** Push a toast from anywhere. A host is mounted automatically when none exists. */
export function pushToast(message: string, kind: ToastKind = 'info', ttlMs = 5000): number {
  const id = nextId++;
  items = [...items, { id, message, kind }];
  emit();
  if (ttlMs > 0) setTimeout(() => dismissToast(id), ttlMs);
  ensureHost();
  return id;
}

export function useToast() {
  return {
    toast: pushToast,
    success: (m: string) => pushToast(m, 'success'),
    error: (m: string) => pushToast(m, 'error', 8000),
    dismiss: dismissToast,
  };
}

/** Optional: mount once in the app shell. If omitted, useToast mounts one lazily. */
export function ToastHost() {
  const [list, setList] = useState(items);
  useEffect(() => {
    hosts++;
    const l = () => setList(items);
    listeners.add(l);
    l();
    return () => {
      hosts--;
      listeners.delete(l);
    };
  }, []);
  return (
    <div className="sk-toasts" role="region" aria-label="Notifications" aria-live="polite">
      {list.map((t) => (
        <div key={t.id} className="sk-toast" data-kind={t.kind} role="status" onClick={() => dismissToast(t.id)}>
          {t.message}
        </div>
      ))}
    </div>
  );
}

/** test helper */
export function _resetToasts() {
  items = [];
  emit();
}
