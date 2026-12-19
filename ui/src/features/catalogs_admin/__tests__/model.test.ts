import {
  buildProperties,
  canAdopt,
  currentVersion,
  isReadOnly,
  MASK,
  sortedJson,
  validateName,
  valuesFromProperties,
  type ConnectorField,
} from '../model';

const fields: ConnectorField[] = [
  { key: 'connection-url', label: 'Connection URL', type: 'text', secret: false, required: true },
  { key: 'connection-password', label: 'Password', type: 'text', secret: true, required: true },
  { key: 'case-insensitive-name-matching', label: 'Case insensitive', type: 'text', secret: false, required: false, default: 'false' },
];

describe('validateName', () => {
  it('accepts server-valid names and rejects others', () => {
    expect(validateName('sales_pg')).toBeNull();
    expect(validateName('Sales')).not.toBeNull();
    expect(validateName('1abc')).not.toBeNull();
    expect(validateName('')).not.toBeNull();
    expect(validateName('system')).not.toBeNull();
  });
});

describe('buildProperties', () => {
  it('flags missing required fields and keeps secrets untrimmed', () => {
    const { properties, errors } = buildProperties(fields, { 'connection-url': ' jdbc:postgresql://h/db ', 'connection-password': '  pw with space ' });
    expect(errors).toEqual({});
    expect(properties['connection-url']).toBe('jdbc:postgresql://h/db');
    expect(properties['connection-password']).toBe('  pw with space ');
  });

  it('reports required fields left empty and skips empty optional ones', () => {
    const { properties, errors } = buildProperties(fields, { 'connection-url': '', 'connection-password': '' });
    expect(errors['connection-url']).toMatch(/required/);
    expect(errors['connection-password']).toBeDefined();
    expect(properties).toEqual({});
  });

  it('keeps existing unknown properties on edit and refuses masked values', () => {
    const { properties, errors } = buildProperties(
      fields,
      { 'connection-url': 'u', 'connection-password': 'p' },
      { 'custom-prop': 'x', 'other-secret': MASK },
    );
    expect(properties['custom-prop']).toBe('x');
    expect(properties).not.toHaveProperty('other-secret');
    expect(errors['other-secret']).toBeDefined();
  });

  it("does not corrupt values containing quotes (escaping is the server's job, values pass verbatim)", () => {
    const { properties } = buildProperties(fields, { 'connection-url': "o'brien", 'connection-password': "p'w" });
    expect(properties['connection-url']).toBe("o'brien");
    expect(properties['connection-password']).toBe("p'w");
  });
});

describe('valuesFromProperties', () => {
  it('blanks secrets and masked values, fills plain ones', () => {
    const v = valuesFromProperties(fields, { 'connection-url': 'u', 'connection-password': MASK });
    expect(v).toEqual({ 'connection-url': 'u', 'connection-password': '', 'case-insensitive-name-matching': '' });
  });
});

describe('versions and access', () => {
  it('sortedJson is stable across key order', () => {
    expect(sortedJson({ b: 1, a: { d: 2, c: 3 } })).toBe(sortedJson({ a: { c: 3, d: 2 }, b: 1 }));
  });

  it('currentVersion prefers current_version, else the highest', () => {
    const vs = [
      { version: 1, properties: { a: '1' } },
      { version: 2, properties: { a: '2' } },
    ];
    expect(currentVersion(vs, 1)?.version).toBe(1);
    expect(currentVersion(vs, null)?.version).toBe(2);
  });

  it('system, jmx and unmanaged catalogs are read-only; unmanaged ones can be adopted', () => {
    expect(isReadOnly({ name: 'system' })).toBe(true);
    expect(canAdopt({ name: 'system' })).toBe(false);
    expect(isReadOnly({ name: 'legacy', managed: false })).toBe(true);
    expect(canAdopt({ name: 'legacy', drift: 'unmanaged' })).toBe(true);
    expect(isReadOnly({ name: 'demo', managed: true, drift: 'in_sync' })).toBe(false);
  });
});
