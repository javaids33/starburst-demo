import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  ConfirmDialog,
  EmptyState,
  ErrorState,
  KeyValueList,
  PageHeader,
  Spinner,
  Tabs,
} from '../../shell/components';
import { catalogApi, useCatalogs, useConnectors, useVersions, useWrite } from './api';
import { EditDrawer } from './EditDrawer';
import HistoryTab from './HistoryTab';
import {
  canAdopt,
  currentVersion,
  driftTone,
  EDIT_WARNING,
  isReadOnly,
  MASK,
  type CatalogRow,
  type TestResult,
} from './model';
import VersionsTab from './VersionsTab';

export default function CatalogDetail() {
  const { name: rawName = '' } = useParams();
  const name = decodeURIComponent(rawName);
  const navigate = useNavigate();
  const catalogs = useCatalogs();
  const templates = useConnectors();
  const versions = useVersions(name);
  const [editOpen, setEditOpen] = useState<null | 'edit' | 'adopt'>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [test, setTest] = useState<{ result?: TestResult; error?: string } | null>(null);
  const [testing, setTesting] = useState(false);

  const setEnabled = useWrite(
    (a: { name: string; enabled: boolean }) => catalogApi.setEnabled(a.name, a.enabled),
    (a) => `${a.enabled ? 'Enabled' : 'Disabled'} ${a.name}`,
  );
  const remove = useWrite(
    (n: string) => catalogApi.remove(n),
    (n) => `Deleted ${n}`,
  );

  if (catalogs.isLoading) return <Spinner label="Loading catalog" />;
  if (catalogs.error) return <ErrorState error={catalogs.error} onRetry={() => void catalogs.refetch()} />;

  const row: CatalogRow | undefined = (catalogs.data ?? []).find((c) => c.name === name);
  if (!row) {
    return (
      <EmptyState
        title={`Catalog "${name}" not found`}
        description="It may have been dropped out of band. The reconcile worker re-creates managed catalogs that are still active."
        action={<Link to="/admin/catalogs">Back to catalogs</Link>}
      />
    );
  }

  const readOnly = isReadOnly(row);
  const live = currentVersion(versions.data ?? [], row.current_version);
  const props = live?.properties ?? {};
  const connectorLabel = (templates.data ?? []).find((t) => t.connector === row.connector)?.label ?? row.connector ?? '-';
  const enabled = row.desired_state !== 'disabled';

  const runTest = async () => {
    setTesting(true);
    setTest(null);
    try {
      setTest({ result: await catalogApi.test(name) });
    } catch (e) {
      setTest({ error: e instanceof Error ? e.message : 'Test failed' });
    } finally {
      setTesting(false);
    }
  };

  const actions = (
    <span style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
      <button type="button" className="sk-btn" disabled={testing} onClick={() => void runTest()}>
        Test
      </button>
      {!readOnly && (
        <button type="button" className="sk-btn" onClick={() => setEditOpen('edit')}>
          Edit
        </button>
      )}
      {!readOnly && (
        <button
          type="button"
          className="sk-btn"
          disabled={setEnabled.isPending}
          onClick={() => setEnabled.mutate({ name, enabled: !enabled })}
        >
          {enabled ? 'Disable' : 'Enable'}
        </button>
      )}
      {canAdopt(row) && (
        <button type="button" className="sk-btn" onClick={() => setEditOpen('adopt')}>
          Adopt
        </button>
      )}
      {!readOnly && (
        <button type="button" className="sk-btn" onClick={() => setDeleteOpen(true)}>
          Delete
        </button>
      )}
    </span>
  );

  const overview = (
    <div style={{ display: 'grid', gap: 12 }}>
      <KeyValueList
        items={[
          { label: 'Connector', value: connectorLabel },
          { label: 'Managed', value: row.managed === false ? 'no' : 'yes' },
          { label: 'Drift', value: <span className="sk-badge" data-tone={driftTone(row.drift)}>{row.drift ?? 'unknown'}</span> },
          { label: 'Desired state', value: row.desired_state ?? '-' },
          { label: 'Live version', value: live ? `v${live.version}` : '-' },
        ]}
      />
      {readOnly && <p className="sk-muted">Read-only: built-in or unmanaged catalogs cannot be edited here.{canAdopt(row) ? ' Adopt it to manage it.' : ''}</p>}
      <div>
        <h3 style={{ margin: '8px 0' }}>Properties (live version)</h3>
        {Object.keys(props).length === 0 ? (
          <p className="sk-muted">No stored properties.</p>
        ) : (
          <KeyValueList
            items={Object.entries(props).map(([k, v]) => ({
              label: <span style={{ fontFamily: 'var(--font-mono)' }}>{k}</span>,
              value: <span style={{ fontFamily: 'var(--font-mono)' }}>{v === MASK ? '****' : String(v)}</span>,
            }))}
          />
        )}
      </div>
      {test && (
        <div role="status">
          {test.error ? (
            <span style={{ color: 'var(--danger)' }}>{test.error}</span>
          ) : (
            <span>
              {test.result?.ok === false ? 'Test failed' : 'Test passed'}
              {test.result?.latency_ms != null ? ` in ${test.result.latency_ms} ms` : ''}
              {test.result?.error ? `: ${test.result.error}` : ''}
            </span>
          )}
        </div>
      )}
    </div>
  );

  return (
    <div>
      <PageHeader
        title={<span style={{ fontFamily: 'var(--font-mono)' }}>{name}</span>}
        subtitle={readOnly ? 'Read-only catalog' : EDIT_WARNING}
        actions={actions}
      />
      <Tabs
        urlParam="tab"
        tabs={[
          { id: 'overview', label: 'Overview', content: overview },
          { id: 'versions', label: 'Versions', content: <VersionsTab name={name} currentVersionNo={row.current_version} readOnly={readOnly} /> },
          { id: 'history', label: 'History', content: <HistoryTab name={name} /> },
        ]}
      />
      {editOpen && (
        <EditDrawer
          open
          mode={editOpen}
          catalog={row}
          templates={templates.data ?? []}
          current={props}
          onClose={() => setEditOpen(null)}
        />
      )}
      <ConfirmDialog
        open={deleteOpen}
        title={`Delete ${name}?`}
        body={<p>Drops the catalog from Trino and removes its managed definition. Type the catalog name to confirm.</p>}
        confirmText="Delete catalog"
        typedName={name}
        danger
        onCancel={() => setDeleteOpen(false)}
        onConfirm={() => {
          setDeleteOpen(false);
          remove.mutate(name, { onSuccess: () => navigate('/admin/catalogs') });
        }}
      />
    </div>
  );
}
