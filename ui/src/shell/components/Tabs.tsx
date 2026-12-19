import { useState, type ReactNode } from 'react';
import { useSearchParams } from 'react-router-dom';

export interface TabDef {
  id: string;
  label: ReactNode;
  content: ReactNode;
}
export interface TabsProps {
  tabs: TabDef[];
  /** controlled value */
  value?: string;
  onChange?: (id: string) => void;
  /** sync the active tab to this URL query param (needs a react-router context) */
  urlParam?: string;
}

function TabsView({ tabs, active, onSelect }: { tabs: TabDef[]; active: string; onSelect: (id: string) => void }) {
  const cur = tabs.find((t) => t.id === active) ?? tabs[0];
  return (
    <div>
      <div className="sk-tabs-bar" role="tablist">
        {tabs.map((t) => (
          <button key={t.id} type="button" role="tab" className="sk-tab" aria-selected={t.id === cur?.id} onClick={() => onSelect(t.id)}>
            {t.label}
          </button>
        ))}
      </div>
      <div className="sk-tab-panel" role="tabpanel">
        {cur?.content}
      </div>
    </div>
  );
}

function LocalTabs({ tabs, value, onChange }: TabsProps) {
  const [inner, setInner] = useState(tabs[0]?.id ?? '');
  const active = value ?? inner;
  return (
    <TabsView
      tabs={tabs}
      active={active}
      onSelect={(id) => {
        if (value === undefined) setInner(id);
        onChange?.(id);
      }}
    />
  );
}

function UrlTabs({ tabs, onChange, urlParam }: TabsProps & { urlParam: string }) {
  const [params, setParams] = useSearchParams();
  const active = params.get(urlParam) ?? tabs[0]?.id ?? '';
  return (
    <TabsView
      tabs={tabs}
      active={active}
      onSelect={(id) => {
        setParams(
          (prev) => {
            const n = new URLSearchParams(prev);
            n.set(urlParam, id);
            return n;
          },
          { replace: true },
        );
        onChange?.(id);
      }}
    />
  );
}

export function Tabs(props: TabsProps) {
  return props.urlParam ? <UrlTabs {...props} urlParam={props.urlParam} /> : <LocalTabs {...props} />;
}
