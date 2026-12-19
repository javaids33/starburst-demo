import { useRef, useState } from 'react';

export function Dropzone({ onFile, disabled }: { onFile: (file: File) => void; disabled?: boolean }) {
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const pick = (files: FileList | null | undefined) => {
    const f = files?.[0];
    if (f && !disabled) onFile(f);
  };

  return (
    <>
      <div
        className="bi-drop"
        data-over={over ? 'true' : 'false'}
        role="button"
        tabIndex={0}
        aria-disabled={disabled ? 'true' : 'false'}
        onClick={() => !disabled && input.current?.click()}
        onKeyDown={(e) => {
          if ((e.key === 'Enter' || e.key === ' ') && !disabled) {
            e.preventDefault();
            input.current?.click();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          pick(e.dataTransfer.files);
        }}
      >
        <span className="bi-drop-title">Drop a .skbundle file here</span>
        <span className="bi-hint">or click to choose a file. Nothing is applied until you select items and press Apply.</span>
      </div>
      <input
        ref={input}
        type="file"
        accept=".skbundle"
        className="bi-file-input"
        aria-label="Bundle file"
        onChange={(e) => {
          pick(e.target.files);
          e.target.value = '';
        }}
      />
    </>
  );
}
