/**
 * Pure code generators: a Trino query -> copy-paste snippets. No React, no network.
 * Passwords are never inlined; snippets read them from the environment.
 */

export interface ConnInfo {
  host: string;
  port: number;
  user: string;
  catalog: string;
  schema: string;
  /** http for local/dev Trino, https when a password is used. */
  scheme?: 'http' | 'https';
  /** Trino Console API base for the console_api_curl snippet. */
  apiBase?: string;
}

export interface SnippetFile {
  filename: string;
  code: string;
}

export interface GeneratedSnippet extends SnippetFile {
  /** Extra files shown under the main one (for example a dbt model or a sidecar query). */
  companions?: SnippetFile[];
}

export type GeneratorId =
  | 'python_trino'
  | 'pandas_sqlalchemy'
  | 'jdbc_java'
  | 'dbt'
  | 'curl_rest'
  | 'console_api_curl'
  | 'sidecar';

export interface SnippetGenerator {
  id: GeneratorId;
  label: string;
  gen: (sql: string, conn: ConnInfo) => GeneratedSnippet;
}

export const DEFAULT_API_BASE = 'http://localhost:8700';

/** Trim, drop trailing semicolons and normalise line endings. */
export function normalizeSql(sql: string): string {
  return sql
    .replace(/\r\n?/g, '\n')
    .trim()
    .replace(/(;\s*)+$/, '')
    .trim();
}

/**
 * Escape SQL for a double-quoted triple string literal (Python """ or Java text block).
 * Backslashes are doubled. A quote is escaped only when it could form a run of three
 * (followed by another quote) or sits at the very end, so the closing delimiter cannot merge
 * with the SQL. Readable SQL such as WHERE city = 'CHI' stays untouched.
 */
export function escapeTripleQuoted(sql: string, quote: '"' | "'" = '"'): string {
  const s = normalizeSql(sql).replace(/\\/g, '\\\\');
  let out = '';
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (c === quote && (i === s.length - 1 || s[i + 1] === quote)) out += '\\' + c;
    else out += c;
  }
  return out;
}

function indentBlock(text: string, indent: string): string {
  return text
    .split('\n')
    .map((line) => (line.length ? indent + line : ''))
    .join('\n');
}

const isHttps = (c: ConnInfo) => c.scheme === 'https';
const baseUrl = (c: ConnInfo) => `${isHttps(c) ? 'https' : 'http'}://${c.host}:${c.port}`;
const catalogOf = (c: ConnInfo) => c.catalog || 'iceberg';
const schemaOf = (c: ConnInfo) => c.schema || 'default';

export interface TableRef {
  catalog?: string;
  schema?: string;
  table: string;
}

/** First table after FROM, split into catalog / schema / table (only the parts the SQL spells out). */
export function firstFromRef(sql: string): TableRef | null {
  const m = /\bfrom\s+((?:"[^"]+"|[\w$]+)(?:\s*\.\s*(?:"[^"]+"|[\w$]+))*)/i.exec(normalizeSql(sql));
  if (!m) return null;
  const parts = m[1].split('.').map((p) => p.trim().replace(/^"|"$/g, ''));
  const table = parts[parts.length - 1];
  if (!table) return null;
  if (parts.length >= 3) return { catalog: parts[parts.length - 3], schema: parts[parts.length - 2], table };
  if (parts.length === 2) return { schema: parts[0], table };
  return { table };
}

/** Connection with catalog/schema taken from the table the query reads, when the SQL names them. */
export function withQueryContext(sql: string, c: ConnInfo): ConnInfo {
  const ref = firstFromRef(sql);
  if (!ref) return c;
  return { ...c, catalog: ref.catalog || c.catalog, schema: ref.schema || c.schema };
}

function pyLines(lines: (string | false)[]): string {
  return lines.filter((l): l is string => l !== false).join('\n');
}

export function genPythonTrino(sql: string, conn: ConnInfo): GeneratedSnippet {
  const c = withQueryContext(sql, conn);
  const https = isHttps(c);
  const code = pyLines([
    '# pip install trino',
    https && 'import os',
    '',
    https && 'from trino.auth import BasicAuthentication',
    'from trino.dbapi import connect',
    '',
    'sql = """',
    escapeTripleQuoted(sql),
    '"""',
    '',
    'conn = connect(',
    `    host="${c.host}",`,
    `    port=${c.port},`,
    `    user="${c.user}",`,
    `    catalog="${catalogOf(c)}",`,
    `    schema="${schemaOf(c)}",`,
    `    http_scheme="${https ? 'https' : 'http'}",`,
    https && `    auth=BasicAuthentication("${c.user}", os.environ["TRINO_PASSWORD"]),`,
    ')',
    'cur = conn.cursor()',
    'cur.execute(sql)',
    'columns = [d[0] for d in cur.description]',
    'for row in cur.fetchall():',
    '    print(dict(zip(columns, row)))',
    '',
  ]);
  return { filename: 'trino_query.py', code };
}

export function genPandasSqlalchemy(sql: string, conn: ConnInfo): GeneratedSnippet {
  const c = withQueryContext(sql, conn);
  const https = isHttps(c);
  const path = `${c.host}:${c.port}/${catalogOf(c)}/${schemaOf(c)}`;
  const urlLine = https
    ? `engine = create_engine(f"trino://${c.user}:{os.environ['TRINO_PASSWORD']}@${path}?protocol=https")`
    : `engine = create_engine("trino://${c.user}@${path}")`;
  const code = pyLines([
    '# pip install "trino[sqlalchemy]" pandas',
    https && 'import os',
    'import pandas as pd',
    'from sqlalchemy import create_engine',
    '',
    'sql = """',
    escapeTripleQuoted(sql),
    '"""',
    '',
    urlLine,
    'df = pd.read_sql(sql, engine)',
    'print(df.head())',
    '',
  ]);
  return { filename: 'trino_pandas.py', code };
}

export function genJdbcJava(sql: string, conn: ConnInfo): GeneratedSnippet {
  const c = withQueryContext(sql, conn);
  const https = isHttps(c);
  const jdbcUrl = `jdbc:trino://${c.host}:${c.port}/${catalogOf(c)}/${schemaOf(c)}${https ? '?SSL=true' : ''}`;
  const body = indentBlock(escapeTripleQuoted(sql), ' '.repeat(12));
  const code = [
    '// Maven: io.trino:trino-jdbc:484',
    'import java.sql.Connection;',
    'import java.sql.DriverManager;',
    'import java.sql.ResultSet;',
    'import java.sql.ResultSetMetaData;',
    'import java.sql.Statement;',
    'import java.util.Properties;',
    '',
    'public class ConsoleQuery {',
    '    public static void main(String[] args) throws Exception {',
    `        String url = "${jdbcUrl}";`,
    '        Properties props = new Properties();',
    `        props.setProperty("user", "${c.user}");`,
    https ? '        props.setProperty("password", System.getenv("TRINO_PASSWORD"));' : '        // No password for local Trino. For https, set "password" from the TRINO_PASSWORD env var.',
    '',
    '        String sql = """',
    body,
    '            """;',
    '',
    '        try (Connection conn = DriverManager.getConnection(url, props);',
    '             Statement stmt = conn.createStatement();',
    '             ResultSet rs = stmt.executeQuery(sql)) {',
    '            ResultSetMetaData md = rs.getMetaData();',
    '            while (rs.next()) {',
    '                for (int i = 1; i <= md.getColumnCount(); i++) {',
    '                    System.out.print(md.getColumnLabel(i) + "=" + rs.getObject(i) + " ");',
    '                }',
    '                System.out.println();',
    '            }',
    '        }',
    '    }',
    '}',
    '',
  ].join('\n');
  return { filename: 'ConsoleQuery.java', code };
}

export function genDbt(sql: string, conn: ConnInfo): GeneratedSnippet {
  const c = withQueryContext(sql, conn);
  const https = isHttps(c);
  const profile = [
    '# profiles.yml (dbt-trino). The profile name must match "profile:" in dbt_project.yml.',
    'console:',
    '  target: dev',
    '  outputs:',
    '    dev:',
    '      type: trino',
    `      method: ${https ? 'ldap' : 'none'}`,
    `      host: ${c.host}`,
    `      port: ${c.port}`,
    `      user: ${c.user}`,
    `      database: ${catalogOf(c)}`,
    `      schema: ${schemaOf(c)}`,
    `      http_scheme: ${https ? 'https' : 'http'}`,
    https && `      password: "{{ env_var('TRINO_PASSWORD') }}"`,
    '      threads: 4',
    '',
  ]
    .filter((l): l is string => l !== false)
    .join('\n');
  const ref = firstFromRef(sql);
  const sourceName = ref?.schema || schemaOf(c);
  const table = ref?.table;
  // Replace the first FROM target with a source() call so dbt tracks lineage.
  const body = table
    ? normalizeSql(sql).replace(
        /(\bfrom\s+)(?:"[^"]+"|[\w$]+)(?:\s*\.\s*(?:"[^"]+"|[\w$]+))*/i,
        (_m, f: string) => `${f}{{ source('${sourceName}', '${table}') }}`,
      )
    : normalizeSql(sql);
  const model = ["{{ config(materialized='table') }}", '', body, ''].join('\n');
  const companions: SnippetFile[] = [{ filename: 'models/my_model.sql', code: model }];
  if (table) {
    companions.push({
      filename: 'models/sources.yml',
      code: [
        'version: 2',
        'sources:',
        `  - name: ${sourceName}`,
        `    database: ${catalogOf(c)}`,
        `    schema: ${schemaOf(c)}`,
        '    tables:',
        `      - name: ${table}`,
        '',
      ].join('\n'),
    });
  }
  return { filename: 'profiles.yml', code: profile, companions };
}

export function genCurlRest(sql: string, conn: ConnInfo): GeneratedSnippet {
  const c = withQueryContext(sql, conn);
  const url = baseUrl(c);
  const https = isHttps(c);
  const code = [
    '#!/usr/bin/env bash',
    '# Trino REST protocol: POST the statement, then follow nextUri until the query finishes.',
    '# Needs curl and jq.',
    'set -euo pipefail',
    '',
    `TRINO_URL="${url}"`,
    "read -r -d '' SQL <<'CONSOLE_SQL' || true",
    normalizeSql(sql),
    'CONSOLE_SQL',
    '',
    'resp=$(curl -sS -X POST "$TRINO_URL/v1/statement" \\',
    `  -H "X-Trino-User: ${c.user}" \\`,
    `  -H "X-Trino-Catalog: ${catalogOf(c)}" \\`,
    `  -H "X-Trino-Schema: ${schemaOf(c)}" \\`,
    '  -H "X-Trino-Source: console-snippet" \\',
    ...(https ? [`  -u "${c.user}:$TRINO_PASSWORD" \\`] : []),
    '  --data-binary "$SQL")',
    '',
    'while true; do',
    "  err=$(echo \"$resp\" | jq -r '.error.message // empty')",
    '  if [ -n "$err" ]; then echo "Query failed: $err" >&2; exit 1; fi',
    "  echo \"$resp\" | jq -r '.data[]? | @tsv'",
    "  next=$(echo \"$resp\" | jq -r '.nextUri // empty')",
    '  [ -z "$next" ] && break',
    `  resp=$(curl -sS -H "X-Trino-User: ${c.user}"${https ? ` -u "${c.user}:$TRINO_PASSWORD"` : ''} "$next")`,
    'done',
    '',
  ].join('\n');
  return { filename: 'trino_query.sh', code };
}

export function genConsoleApiCurl(sql: string, conn: ConnInfo): GeneratedSnippet {
  const c = withQueryContext(sql, conn);
  const api = (c.apiBase ?? DEFAULT_API_BASE).replace(/\/+$/, '');
  const payload = JSON.stringify(
    { sql: normalizeSql(sql), catalog: catalogOf(c), schema: schemaOf(c), source: 'console-snippet' },
    null,
    2,
  );
  const code = [
    '# Trino Console control plane: runs the query through the API with your identity.',
    `curl -sS -X POST "${api}/api/v1/query" \\`,
    '  -H "Content-Type: application/json" \\',
    `  -H "X-Console-User: ${c.user}" \\`,
    "  --data-binary @- <<'CONSOLE_JSON'",
    payload,
    'CONSOLE_JSON',
    '',
  ].join('\n');
  return { filename: 'console_query.sh', code };
}

/** First table referenced after FROM, as [schema, table] when it can be read from the SQL. */
export function firstFromTable(sql: string): string | null {
  return firstFromRef(sql)?.table ?? null;
}

export function genSidecar(sql: string, conn: ConnInfo): GeneratedSnippet {
  const c = withQueryContext(sql, conn);
  const ns = schemaOf(c);
  const env = [
    '# Starkey sidecar settings (STARKEY_* env vars, see sidecar/src/starkey/config.py).',
    '# The REST API listens on STARKEY_REST_PORT (default 8765).',
    '#',
    '# Read-only (preset "minimal-readonly"): DuckDB in memory, no Starburst/HMS/Iceberg writes.',
    '#   STARKEY_PRESET=minimal-readonly',
    '#',
    '# Read-write (preset "full-readwrite"): Trino + HMS + Iceberg enabled, so POST /push can write',
    '# tables in the namespaces this pod owns.',
    '#   STARKEY_PRESET=full-readwrite',
    `#   STARKEY_OWNED_NAMESPACES=${ns}`,
    '',
    'STARKEY_MODE=dev',
    `STARKEY_STARBURST_HOST=${c.host}`,
    `STARKEY_STARBURST_PORT=${c.port}`,
    `STARKEY_STARBURST_CATALOG=${catalogOf(c)}`,
    `STARKEY_STARBURST_SCHEMA=${ns}`,
    `STARKEY_STARBURST_TLS_ENABLED=${isHttps(c) ? 'true' : 'false'}`,
    'STARKEY_REST_PORT=8765',
    '',
  ].join('\n');
  const query = [
    '# POST /query on the Starkey REST port. Response: columns, rows, row_count, engine, routing_reason.',
    "# Add \"format\": \"arrow\" | \"parquet\" | \"csv\" for other encodings.",
    "curl -sS -X POST localhost:8765/query -H 'Content-Type: application/json' --data-binary @- <<'CONSOLE_JSON'",
    JSON.stringify({ sql: normalizeSql(sql), format: 'json' }, null, 2),
    'CONSOLE_JSON',
    '',
  ].join('\n');
  return { filename: 'starkey.env', code: env, companions: [{ filename: 'starkey_query.sh', code: query }] };
}

export const GENERATORS: SnippetGenerator[] = [
  { id: 'python_trino', label: 'Python (trino)', gen: genPythonTrino },
  { id: 'pandas_sqlalchemy', label: 'pandas + SQLAlchemy', gen: genPandasSqlalchemy },
  { id: 'jdbc_java', label: 'JDBC (Java)', gen: genJdbcJava },
  { id: 'dbt', label: 'dbt', gen: genDbt },
  { id: 'curl_rest', label: 'curl (Trino REST)', gen: genCurlRest },
  { id: 'console_api_curl', label: 'curl (Trino Console API)', gen: genConsoleApiCurl },
  { id: 'sidecar', label: 'Starkey sidecar', gen: genSidecar },
];

export function generate(id: GeneratorId, sql: string, conn: ConnInfo): GeneratedSnippet {
  const g = GENERATORS.find((x) => x.id === id);
  if (!g) throw new Error(`unknown generator ${id}`);
  return g.gen(sql, conn);
}
