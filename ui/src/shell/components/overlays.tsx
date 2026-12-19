import { useEffect, useRef, useState, type ReactNode } from 'react';

export interface ModalProps {
  open: boolean;
  onClose: () => void;
  title?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  width?: number | string;
}

function useEscape(open: boolean, onClose: () => void) {
  const ref = useRef(onClose);
  ref.current = onClose;
  useEffect(() => {
    if (!open) return;
    const h = (e: KeyboardEvent) => {
      if (e.key === 'Escape') ref.current();
    };
    document.addEventListener('keydown', h);
    return () => document.removeEventListener('keydown', h);
  }, [open]);
}

function Overlay({ open, onClose, title, children, footer, width, side }: ModalProps & { side?: 'right' }) {
  useEscape(open, onClose);
  if (!open) return null;
  return (
    <div className="sk-overlay" data-side={side} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`sk-modal${side ? ' sk-drawer' : ''}`} role="dialog" aria-modal="true" aria-label={typeof title === 'string' ? title : undefined} style={{ width: width ?? (side ? 480 : 560) }}>
        <div className="sk-modal-head">
          <span>{title}</span>
          <button type="button" className="sk-btn" aria-label="Close" onClick={onClose}>
            x
          </button>
        </div>
        <div className="sk-modal-body">{children}</div>
        {footer != null && <div className="sk-modal-foot">{footer}</div>}
      </div>
    </div>
  );
}

export function Modal(props: ModalProps) {
  return <Overlay {...props} />;
}
export function Drawer(props: ModalProps) {
  return <Overlay {...props} side="right" />;
}

export interface ConfirmDialogProps {
  open: boolean;
  title: ReactNode;
  body?: ReactNode;
  confirmText?: string;
  /** the user must type this exactly before Confirm is enabled */
  typedName?: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({ open, title, body, confirmText = 'Confirm', typedName, danger, onConfirm, onCancel }: ConfirmDialogProps) {
  const [typed, setTyped] = useState('');
  useEffect(() => {
    if (!open) setTyped('');
  }, [open]);
  const blocked = typedName != null && typed !== typedName;
  return (
    <Modal
      open={open}
      onClose={onCancel}
      title={title}
      width={460}
      footer={
        <>
          <button type="button" className="sk-btn" onClick={onCancel}>
            Cancel
          </button>
          <button type="button" className={`sk-btn ${danger ? 'sk-btn-danger' : 'sk-btn-primary'}`} disabled={blocked} onClick={onConfirm}>
            {confirmText}
          </button>
        </>
      }
    >
      <div>{body}</div>
      {typedName != null && (
        <label style={{ display: 'block', marginTop: 12 }}>
          <span className="sk-muted">
            Type <strong className="sk-mono">{typedName}</strong> to confirm
          </span>
          <input className="sk-input" style={{ display: 'block', width: '100%', marginTop: 4 }} aria-label="Confirmation name" value={typed} onChange={(e) => setTyped(e.target.value)} autoFocus />
        </label>
      )}
    </Modal>
  );
}
