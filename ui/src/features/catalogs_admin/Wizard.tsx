import { useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { ErrorState, PageHeader, Spinner } from '../../shell/components';
import { catalogApi, errorText, useConnectors, useWrite } from './api';
import { ConnectorForm } from './ConnectorForm';
import { buildProperties, defaultValues, PLAINTEXT_WARNING, validateName, type ConnectorTemplate, type TestResult } from './model';

type Step = 'connector' | 'configure' | 'review';

export default function CatalogWizard() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const templates = useConnectors();
  const list: ConnectorTemplate[] = templates.data ?? [];

  const requested = params.get('connector') ?? '';
  const [connector, setConnector] = useState<string>(requested);
  const [step, setStep] = useState<Step>(requested ? 'configure' : 'connector');
  const [name, setName] = useState('');
  const [values, setValues] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [nameError, setNameError] = useState<string | null>(null);
  const [test, setTest] = useState<{ result?: TestResult; error?: string } | null>(null);

  const tpl = list.find((t) => t.connector === connector);

  const create = useWrite(
    (body: { name: string; connector: string; properties: Record<string, string> }) => catalogApi.create(body),
    (a) => `Created catalog ${a.name}`,
  );

  if (templates.isLoading) return <Spinner label="Loading connectors" />;
  if (templates.error) return <ErrorState error={templates.error} onRetry={() => void templates.refetch()} />;

  const chooseConnector = (c: string) => {
    setConnector(c);
    const t = list.find((x) => x.connector === c);
    setValues(t ? defaultValues(t.fields) : {});
    setErrors({});
    setTest(null);
  };

  const toConfigure = () => {
    if (!tpl) return;
    setValues((v) => (Object.keys(v).length ? v : defaultValues(tpl.fields)));
    setStep('configure');
  };

  const toReview = () => {
    if (!tpl) return;
    const nErr = validateName(name.trim());
    setNameError(nErr);
    const { errors: fErr } = buildProperties(tpl.fields, values);
    setErrors(fErr);
    if (nErr || Object.keys(fErr).length) return;
    setTest(null);
    setStep('review');
  };

  const built = tpl ? buildProperties(tpl.fields, values) : { properties: {}, errors: {} };

  const runTest = async () => {
    if (!tpl) return;
    setTest(null);
    try {
      const result = await catalogApi.test(name.trim(), { connector: tpl.connector, properties: built.properties });
      setTest({ result });
    } catch (e) {
      setTest({ error: errorText(e) });
    }
  };

  const submit = () => {
    if (!tpl) return;
    create.mutate(
      { name: name.trim(), connector: tpl.connector, properties: built.properties },
      { onSuccess: () => navigate(`/admin/catalogs/${encodeURIComponent(name.trim())}`) },
    );
  };

  return (
    <div>
      <PageHeader title="New catalog" subtitle="Pick a connector, fill its properties, test, then create." actions={<Link to="/admin/catalogs">Back to catalogs</Link>} />
      <ol className="sk-muted" style={{ display: 'flex', gap: 12, listStyle: 'none', padding: 0 }} aria-label="Steps">
        <li aria-current={step === 'connector' ? 'step' : undefined}>1. Connector</li>
        <li aria-current={step === 'configure' ? 'step' : undefined}>2. Properties</li>
        <li aria-current={step === 'review' ? 'step' : undefined}>3. Test and create</li>
      </ol>

      {(step === 'connector' || (step === 'configure' && !tpl)) && (
        <section aria-label="Connector">
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(180px, 1fr))', gap: 8 }}>
            {list.map((t) => (
              <button
                key={t.connector}
                type="button"
                className="sk-btn"
                aria-pressed={connector === t.connector}
                onClick={() => chooseConnector(t.connector)}
                style={{ textAlign: 'left' }}
              >
                <strong>{t.label}</strong>
                <div className="sk-muted" style={{ fontFamily: 'var(--font-mono)' }}>
                  {t.connector}
                </div>
              </button>
            ))}
          </div>
          <div style={{ marginTop: 12 }}>
            <button type="button" className="sk-btn" disabled={!tpl} onClick={toConfigure}>
              Next
            </button>
          </div>
        </section>
      )}

      {step === 'configure' && tpl && (
        <section aria-label="Properties" style={{ display: 'grid', gap: 12, maxWidth: 640 }}>
          <div>
            <label htmlFor="cat-name">Catalog name *</label>
            <input
              id="cat-name"
              value={name}
              placeholder="e.g. sales_pg"
              aria-invalid={nameError ? true : undefined}
              onChange={(e) => setName(e.target.value)}
              style={{ width: '100%', fontFamily: 'var(--font-mono)' }}
            />
            {nameError && (
              <span role="alert" style={{ color: 'var(--danger)' }}>
                {nameError}
              </span>
            )}
          </div>
          <ConnectorForm
            idPrefix="wiz"
            fields={tpl.fields}
            values={values}
            errors={errors}
            onChange={(k, v) => setValues((cur) => ({ ...cur, [k]: v }))}
          />
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="sk-btn" onClick={() => setStep('connector')}>
              Back
            </button>
            <button type="button" className="sk-btn" onClick={toReview}>
              Next: test
            </button>
          </div>
        </section>
      )}

      {step === 'review' && tpl && (
        <section aria-label="Review" style={{ display: 'grid', gap: 12, maxWidth: 640 }}>
          <dl style={{ display: 'grid', gridTemplateColumns: 'max-content 1fr', gap: '4px 12px' }}>
            <dt>Name</dt>
            <dd style={{ margin: 0, fontFamily: 'var(--font-mono)' }}>{name.trim()}</dd>
            <dt>Connector</dt>
            <dd style={{ margin: 0 }}>{tpl.label}</dd>
            <dt>Properties</dt>
            <dd style={{ margin: 0, fontFamily: 'var(--font-mono)' }}>
              {Object.entries(built.properties).map(([k, v]) => {
                const secret = tpl.fields.find((f) => f.key === k)?.secret;
                return (
                  <div key={k}>
                    {k} = {secret ? '********' : v}
                  </div>
                );
              })}
            </dd>
          </dl>
          <div role="note" style={{ border: '1px solid var(--warn)', padding: 8, borderRadius: 4 }}>
            {PLAINTEXT_WARNING}
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <button type="button" className="sk-btn" onClick={() => void runTest()}>
              Test connection
            </button>
            {test?.error && <span role="alert" style={{ color: 'var(--danger)' }}>{test.error}</span>}
            {test?.result && (
              <span role="status">
                {test.result.ok === false ? 'Test failed' : 'Test passed'}
                {test.result.latency_ms != null ? ` (${test.result.latency_ms} ms)` : ''}
                {test.result.error ? `: ${test.result.error}` : ''}
              </span>
            )}
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="sk-btn" onClick={() => setStep('configure')}>
              Back
            </button>
            <button type="button" className="sk-btn" disabled={create.isPending} onClick={submit}>
              Create catalog
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
