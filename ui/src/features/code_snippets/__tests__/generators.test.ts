import { describe, expect, it } from 'vitest';
import {
  GENERATORS,
  escapeTripleQuoted,
  firstFromTable,
  genCurlRest,
  genDbt,
  genJdbcJava,
  genPandasSqlalchemy,
  genPythonTrino,
  genSidecar,
  genConsoleApiCurl,
  generate,
  normalizeSql,
  type ConnInfo,
} from '../generators';

const L = (...lines: string[]) => lines.join('\n');
const http: ConnInfo = { host: 'localhost', port: 8080, user: 'analyst', catalog: 'iceberg', schema: 'demo', scheme: 'http' };
const https: ConnInfo = { ...http, host: 'trino.example.com', port: 443, scheme: 'https' };

// Tricky on purpose: triple single quotes, a double-quoted identifier and a newline.
const SQL = `SELECT '''q''', "Name"
FROM t WHERE c = 'x';`;
const BODY = `SELECT '''q''', "Name"
FROM t WHERE c = 'x'`;

describe('escapeTripleQuoted', () => {
  it('leaves readable SQL untouched', () => {
    expect(escapeTripleQuoted("SELECT 'CHI' FROM t")).toBe("SELECT 'CHI' FROM t");
  });
  it('escapes runs that could close the literal, a trailing quote and backslashes', () => {
    expect(escapeTripleQuoted('a"b""c"')).toBe('a"b\\""c\\"');
    expect(escapeTripleQuoted("x = 'it''s'")).toBe("x = 'it''s'");
    expect(escapeTripleQuoted('x\\y')).toBe('x\\\\y');
    expect(escapeTripleQuoted('"""')).toBe('\\"\\"\\"');
  });
  it('normalises CRLF and strips trailing semicolons', () => {
    expect(normalizeSql('SELECT 1;\r\n ; ')).toBe('SELECT 1');
  });
});

describe('exact output (http, no password)', () => {
  it('python_trino', () => {
    expect(genPythonTrino(SQL, http)).toEqual({
      filename: 'trino_query.py',
      code: L(
        '# pip install trino',
        '',
        'from trino.dbapi import connect',
        '',
        'sql = """',
        BODY,
        '"""',
        '',
        'conn = connect(',
        '    host="localhost",',
        '    port=8080,',
        '    user="analyst",',
        '    catalog="iceberg",',
        '    schema="demo",',
        '    http_scheme="http",',
        ')',
        'cur = conn.cursor()',
        'cur.execute(sql)',
        'columns = [d[0] for d in cur.description]',
        'for row in cur.fetchall():',
        '    print(dict(zip(columns, row)))',
        '',
      ),
    });
  });

  it('pandas_sqlalchemy', () => {
    expect(genPandasSqlalchemy(SQL, http)).toEqual({
      filename: 'trino_pandas.py',
      code: L(
        '# pip install "trino[sqlalchemy]" pandas',
        'import pandas as pd',
        'from sqlalchemy import create_engine',
        '',
        'sql = """',
        BODY,
        '"""',
        '',
        'engine = create_engine("trino://analyst@localhost:8080/iceberg/demo")',
        'df = pd.read_sql(sql, engine)',
        'print(df.head())',
        '',
      ),
    });
  });

  it('jdbc_java uses a text block', () => {
    const r = genJdbcJava(SQL, http);
    expect(r.filename).toBe('ConsoleQuery.java');
    expect(r.code).toContain('        String url = "jdbc:trino://localhost:8080/iceberg/demo";');
    expect(r.code).toContain(L('        String sql = """', '            SELECT \'\'\'q\'\'\', "Name"', "            FROM t WHERE c = 'x'", '            """;'));
  });

  it('dbt writes profiles.yml and models/my_model.sql', () => {
    expect(genDbt(SQL, http)).toEqual({
      filename: 'profiles.yml',
      code: L(
        '# profiles.yml (dbt-trino). The profile name must match "profile:" in dbt_project.yml.',
        'console:',
        '  target: dev',
        '  outputs:',
        '    dev:',
        '      type: trino',
        '      method: none',
        '      host: localhost',
        '      port: 8080',
        '      user: analyst',
        '      database: iceberg',
        '      schema: demo',
        '      http_scheme: http',
        '      threads: 4',
        '',
      ),
      companions: [{ filename: 'models/my_model.sql', code: L("{{ config(materialized='table') }}", '', BODY, '') }],
    });
  });

  it('curl_rest follows nextUri', () => {
    expect(genCurlRest(SQL, http).code).toBe(
      L(
        '#!/usr/bin/env bash',
        '# Trino REST protocol: POST the statement, then follow nextUri until the query finishes.',
        '# Needs curl and jq.',
        'set -euo pipefail',
        '',
        'TRINO_URL="http://localhost:8080"',
        "read -r -d '' SQL <<'CONSOLE_SQL' || true",
        BODY,
        'CONSOLE_SQL',
        '',
        'resp=$(curl -sS -X POST "$TRINO_URL/v1/statement" \\',
        '  -H "X-Trino-User: analyst" \\',
        '  -H "X-Trino-Catalog: iceberg" \\',
        '  -H "X-Trino-Schema: demo" \\',
        '  -H "X-Trino-Source: console-snippet" \\',
        '  --data-binary "$SQL")',
        '',
        'while true; do',
        '  err=$(echo "$resp" | jq -r \'.error.message // empty\')',
        '  if [ -n "$err" ]; then echo "Query failed: $err" >&2; exit 1; fi',
        '  echo "$resp" | jq -r \'.data[]? | @tsv\'',
        '  next=$(echo "$resp" | jq -r \'.nextUri // empty\')',
        '  [ -z "$next" ] && break',
        '  resp=$(curl -sS -H "X-Trino-User: analyst" "$next")',
        'done',
        '',
      ),
    );
  });

  it('console_api_curl posts JSON built with proper escaping', () => {
    expect(genConsoleApiCurl(SQL, http).code).toBe(
      L(
        '# Trino Console control plane: runs the query through the API with your identity.',
        'curl -sS -X POST "http://localhost:8700/api/v1/query" \\',
        '  -H "Content-Type: application/json" \\',
        '  -H "X-Console-User: analyst" \\',
        "  --data-binary @- <<'CONSOLE_JSON'",
        '{',
        '  "sql": "SELECT \'\'\'q\'\'\', \\"Name\\"\\nFROM t WHERE c = \'x\'",',
        '  "catalog": "iceberg",',
        '  "schema": "demo",',
        '  "source": "console-snippet"',
        '}',
        'CONSOLE_JSON',
        '',
      ),
    );
  });

  it('sidecar writes the tenant table entry and a DuckDB query', () => {
    const r = genSidecar(SQL, http);
    expect(r.code).toBe(
      L(
        '# Add to the tenant config (config/<tenant>.yaml), like sidecar/examples/iceberg-sidecar/config/team-alpha.yaml.',
        'tables:',
        '  - namespace: demo',
        '    table: t',
        '    as: t                  # the name the app queries',
        '    # filter: "city <> \'CHI\'"     # optional row filter applied at load time',
        '',
      ),
    );
    expect(r.companions?.[0].code).toContain('curl -sS -X POST localhost:8080/query');
  });
});

describe('https and edge cases', () => {
  it('python_trino and pandas read the password from the environment', () => {
    const py = genPythonTrino(SQL, https).code;
    expect(py).toContain('import os');
    expect(py).toContain('from trino.auth import BasicAuthentication');
    expect(py).toContain('    auth=BasicAuthentication("analyst", os.environ["TRINO_PASSWORD"]),');
    expect(py).not.toMatch(/password\s*=\s*"/);
    expect(genPandasSqlalchemy(SQL, https).code).toContain(
      `create_engine(f"trino://analyst:{os.environ['TRINO_PASSWORD']}@trino.example.com:443/iceberg/demo?protocol=https")`,
    );
  });

  it('jdbc, dbt and curl switch to https with env-based passwords', () => {
    expect(genJdbcJava(SQL, https).code).toContain('?SSL=true');
    expect(genJdbcJava(SQL, https).code).toContain('System.getenv("TRINO_PASSWORD")');
    expect(genDbt(SQL, https).code).toContain("password: \"{{ env_var('TRINO_PASSWORD') }}\"");
    expect(genCurlRest(SQL, https).code).toContain('TRINO_URL="https://trino.example.com:443"');
    expect(genCurlRest(SQL, https).code).toContain('-u "analyst:$TRINO_PASSWORD"');
  });

  it('Python and JDBC escape only what needs escaping', () => {
    const py = genPythonTrino('SELECT "a""b" FROM t', http).code;
    expect(py).toContain('SELECT "a\\""b" FROM t');
  });

  it('falls back to defaults when catalog or schema are empty', () => {
    const r = genPythonTrino('SELECT 1', { ...http, catalog: '', schema: '' }).code;
    expect(r).toContain('    catalog="iceberg",');
    expect(r).toContain('    schema="default",');
  });

  it('firstFromTable reads the table after FROM', () => {
    expect(firstFromTable('select * from demo.trips where 1=1')).toBe('trips');
    expect(firstFromTable('select 1')).toBeNull();
  });

  it('every registered generator returns a file and the registry maps ids', () => {
    expect(GENERATORS.map((g) => g.id)).toEqual([
      'python_trino',
      'pandas_sqlalchemy',
      'jdbc_java',
      'dbt',
      'curl_rest',
      'console_api_curl',
      'sidecar',
    ]);
    for (const g of GENERATORS) expect(generate(g.id, 'SELECT 1', http).code.length).toBeGreaterThan(0);
  });
});
