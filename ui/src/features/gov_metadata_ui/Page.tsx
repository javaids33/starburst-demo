import { useCallback, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useFeatureInstalled, useFeatures } from '../../shell/api';
import { EmptyState, PageHeader, Spinner, Tabs } from '../../shell/components';
import { ObjectTree, SearchResults } from './Tree';
import { TagsTab } from './TagsTab';
import { ContactsTab } from './ContactsTab';
import { HistoryTab } from './HistoryTab';
import { ObjectSuggestionsTab } from './ObjectSuggestionsTab';
import type { TreeNode } from './model';
import './metadata.css';

/** Right-hand detail for one object: tags, contacts, history and its pending suggestions. */
export function ObjectPanel({ fqn, level }: { fqn: string; level: string }) {
  return (
    <div className="gm-panel" data-testid="gm-panel">
      <div className="gm-panel-head">
        <span className="gm-pill">{level || 'object'}</span>
        <span className="sk-mono" data-testid="gm-panel-fqn">
          {fqn}
        </span>
      </div>
      <Tabs
        key={fqn}
        tabs={[
          { id: 'tags', label: 'Tags', content: <TagsTab fqn={fqn} /> },
          { id: 'contacts', label: 'Contacts', content: <ContactsTab fqn={fqn} /> },
          { id: 'history', label: 'History', content: <HistoryTab fqn={fqn} /> },
          { id: 'suggestions', label: 'Suggestions', content: <ObjectSuggestionsTab fqn={fqn} /> },
        ]}
      />
    </div>
  );
}

/** Governance metadata console: lazy object tree on the left, object detail on the right. */
export default function MetadataConsole() {
  const features = useFeatures();
  const inventoryOn = useFeatureInstalled('gov_inventory');
  const [params, setParams] = useSearchParams();
  const [query, setQuery] = useState('');
  const [untagged, setUntagged] = useState(false);
  const fqn = params.get('fqn') ?? '';
  const level = params.get('level') ?? '';

  const select = useCallback((n: TreeNode) => setParams({ fqn: n.id, level: n.kind }), [setParams]);

  if (features.isLoading) return <Spinner label="Loading features" />;
  if (!inventoryOn) {
    return (
      <EmptyState
        title="Inventory is not running"
        description="The governance inventory (gov_inventory) must be enabled before objects can be browsed."
      />
    );
  }

  return (
    <div className="gm-page">
      <PageHeader
        title="Metadata console"
        subtitle="Browse catalog objects, edit tags and contacts, and review suggestions."
        actions={<Link to="/governance/suggestions">Review suggestions</Link>}
      />
      <div className="gm-split">
        <aside className="gm-left" aria-label="Objects">
          <div className="gm-controls">
            <input
              type="search"
              className="gm-input"
              aria-label="Search objects"
              placeholder="Search fqn…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <label className="gm-check">
              <input type="checkbox" checked={untagged} onChange={(e) => setUntagged(e.target.checked)} />
              Untagged only
            </label>
          </div>
          <div className="gm-tree-scroll">
            {query.trim() ? (
              <SearchResults q={query.trim().toLowerCase()} untagged={untagged} selected={fqn} onSelect={select} />
            ) : (
              <ObjectTree untagged={untagged} selected={fqn} onSelect={select} />
            )}
          </div>
        </aside>
        <section className="gm-right" aria-label="Object details">
          {fqn ? (
            <ObjectPanel fqn={fqn} level={level} />
          ) : (
            <EmptyState title="Select an object" description="Pick a catalog, schema, table or column on the left." />
          )}
        </section>
      </div>
    </div>
  );
}

