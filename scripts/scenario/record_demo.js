// Records one chapter of the Trino Console demo. Usage: node record.js <A|B|C|D|E|F>  (params in /work/params.json)
// Runs inside the mcp/playwright image on the trino-console_default network, with the work dir mounted at /work.
// params.json: dag, healthy_run, failed_run, failed_job_run, mv_supplier, mv_exec (Acme scenario ids), dbt_dag, dbt_run,
// mv_15m (shared catalog ids), cb_line, cb_idle (chapter A chargeback captions, checked against the page) and e: {...}
// fallback captions for chapter E (used only when the live numbers cannot be read from the page).
// Segment H is chapter E's dataset-heat scene on its own, for splicing into an existing E: it opens on the catalogs
// page under a magenta marker and ends under one, so the clip between the two markers drops in where E's heat
// scene was (after the catalogs caption, before the MV list loads).
const { chromium } = require('/app/node_modules/playwright-core');
const fs = require('fs');
const P = JSON.parse(fs.readFileSync('/work/params.json', 'utf8'));
const SEG = process.argv[2];
const BASE = 'http://ui:80';
const W = 1280, H = 800;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const OVERLAY = () => {
  const install = () => {
    if (document.getElementById('demo-cap')) return;
    const st = document.createElement('style');
    st.textContent = `#demo-cap{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);max-width:1100px;width:calc(100% - 80px);
      background:rgba(14,20,32,.92);color:#fff;font:500 20px/1.35 'Segoe UI',Arial,sans-serif;padding:14px 22px;border-radius:10px;
      z-index:2147483647;box-shadow:0 8px 30px rgba(0,0,0,.35);pointer-events:none}
      #demo-cap small{display:block;font-size:14.5px;color:#b9c4d8;font-weight:400;margin-top:4px}
      #demo-cap:empty{display:none}
      #demo-cur{position:fixed;width:22px;height:22px;border-radius:50%;background:rgba(58,109,240,.35);border:2px solid #3a6df0;
      z-index:2147483646;pointer-events:none;transform:translate(-50%,-50%);transition:left .55s ease,top .55s ease;left:640px;top:400px}
      #demo-cur.click{background:rgba(58,109,240,.75)}`;
    document.documentElement.appendChild(st);
    const c = document.createElement('div'); c.id = 'demo-cap'; document.documentElement.appendChild(c);
    const k = document.createElement('div'); k.id = 'demo-cur'; document.documentElement.appendChild(k);
  };
  window.__cap = (t, s) => {
    const c = document.getElementById('demo-cap'); if (!c) return;
    c.innerHTML = t ? `${t}${s ? `<small>${s}</small>` : ''}` : '';
    try { sessionStorage.setItem('demo-cap', JSON.stringify([t, s])); } catch (e) {}
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install); else install();
};

(async () => {
  const browser = await chromium.launch({ args: ['--no-sandbox'], executablePath: '/ms-playwright/chromium-1178/chrome-linux/chrome' });
  const ctx = await browser.newContext({ viewport: { width: W, height: H }, recordVideo: { dir: '/work/raw', size: { width: W, height: H } } });
  await ctx.addInitScript((u) => { try { if (!localStorage.getItem('demo-user-set')) localStorage.setItem('console.user', u); } catch (e) {} }, 'admin');
  await ctx.addInitScript(OVERLAY);
  const page = await ctx.newPage();
  const t0 = Date.now();
  const stamp = () => ((Date.now() - t0) / 1000).toFixed(1);

  const cap = (t, s) => {
    if (t) console.log(`[${stamp()}s] CAPTION ${t}${s ? ' | ' + s : ''}`);
    return page.evaluate(([a, b]) => window.__cap && window.__cap(a, b), [t, s || '']).catch(() => {});
  };
  // Log what is on screen, so captions can be checked against the live UI.
  const snap = async (label, n = 700) => {
    const txt = (await page.locator('main').first().innerText({ timeout: 3000 }).catch(() => '')).replace(/\s+/g, ' ');
    console.log(`[${stamp()}s] SCREEN ${label}: ${txt.slice(0, n)}`);
  };
  const go = async (path, t, s, hold = 5200) => {
    await cap('');
    try { await page.goto(BASE + path, { waitUntil: 'networkidle', timeout: 30000 }); } catch (e) { console.log('goto', path, e.message.slice(0, 80)); }
    await sleep(600); await cap(t, s); await sleep(hold);
  };
  const point = async (loc) => {
    const b = await loc.boundingBox(); if (!b) throw new Error('no box');
    await page.evaluate(([x, y]) => { const k = document.getElementById('demo-cur'); if (k) { k.style.left = x + 'px'; k.style.top = y + 'px'; } }, [b.x + b.width / 2, b.y + b.height / 2]);
    await sleep(700);
  };
  const click = async (loc, t, s, hold = 4200) => {
    try {
      loc = loc.first(); await loc.scrollIntoViewIfNeeded({ timeout: 4000 }); await point(loc);
      await page.evaluate(() => document.getElementById('demo-cur')?.classList.add('click'));
      await loc.click({ timeout: 4000 });
      await page.evaluate(() => document.getElementById('demo-cur')?.classList.remove('click'));
      await page.waitForLoadState('networkidle', { timeout: 10000 }).catch(() => {});
    } catch (e) { console.log('click failed:', t, e.message.slice(0, 80)); }
    if (t) await cap(t, s); await sleep(hold);
  };
  const hover = async (loc, t, s, hold = 4000) => {
    try { loc = loc.first(); await loc.scrollIntoViewIfNeeded({ timeout: 4000 }); await point(loc); } catch (e) { console.log('hover failed:', t, e.message.slice(0, 80)); }
    if (t) await cap(t, s); await sleep(hold);
  };
  const choose = async (sel, value, t, s, hold = 4200) => {
    try {
      sel = sel.first(); await point(sel);
      if (value instanceof RegExp) {
        value = await sel.evaluate((el, src) => { const re = new RegExp(src); const o = [...el.options].find((x) => re.test(x.text.trim())); return o ? o.value : null; }, value.source);
      }
      await sel.selectOption(value); await page.waitForLoadState('networkidle', { timeout: 10000 }).catch(() => {});
    } catch (e) { console.log('select failed:', t, e.message.slice(0, 80)); }
    if (t) await cap(t, s); await sleep(hold);
  };
  const fill = async (loc, text, delay = 60) => {
    try { loc = loc.first(); await point(loc); await loc.click(); await loc.fill(''); await page.keyboard.type(text, { delay }); await page.waitForLoadState('networkidle', { timeout: 8000 }).catch(() => {}); }
    catch (e) { console.log('fill failed:', text, e.message.slice(0, 80)); }
  };
  // Smoothly scroll a card (found by its heading) to the top of the content area.
  const toCard = async (name, t, s, hold = 4800) => {
    try {
      const h = page.getByRole('heading', { name, exact: false }).first();
      await h.evaluate((el) => (el.closest('section,article') || el.parentElement.parentElement || el).scrollIntoView({ behavior: 'smooth', block: 'start' }));
      await sleep(900);
    } catch (e) { console.log('card failed:', name, e.message.slice(0, 80)); }
    if (t) await cap(t, s); await sleep(hold);
  };
  // Smoothly scroll an element to the top of its scroll container.
  const scrollEl = async (loc, t, s, hold = 4800) => {
    try { await loc.first().evaluate((el) => el.scrollIntoView({ behavior: 'smooth', block: 'start' })); await sleep(900); }
    catch (e) { console.log('scroll failed:', t, e.message.slice(0, 80)); }
    if (t) await cap(t, s); await sleep(hold);
  };
  const card = async (title, sub, foot, hold = 4200) => {
    await page.setContent(`<html><body style="margin:0;height:100vh;display:grid;place-items:center;background:#0f1522;color:#fff;font-family:'Segoe UI',Arial,sans-serif">
      <div style="text-align:center;max-width:980px;padding:0 40px"><div style="font-size:15px;letter-spacing:.14em;text-transform:uppercase;color:#7096ff;margin-bottom:18px">${foot || 'Trino Console demo'}</div>
      <div style="font-size:44px;font-weight:700;line-height:1.2">${title}</div><div style="font-size:21px;color:#b9c4d8;margin-top:18px;line-height:1.45">${sub || ''}</div></div></body></html>`);
    console.log(`[${stamp()}s] CARD ${title}`);
    await sleep(hold);
  };
  // A magenta corner marker: frames showing it are cut in post (long server-side waits).
  const mark = (on) => page.evaluate((v) => {
    let m = document.getElementById('demo-cut');
    if (v && !m) { m = document.createElement('div'); m.id = 'demo-cut'; m.style.cssText = 'position:fixed;left:0;top:0;width:12px;height:12px;background:#ff00ff;z-index:2147483647'; document.documentElement.appendChild(m); }
    if (!v && m) m.remove();
    console.log('mark', v);
  }, on).then(() => console.log(`[${stamp()}s] MARK ${on}`)).catch(() => {});
  const mainText = async () => (await page.locator('main').first().innerText({ timeout: 3000 }).catch(() => '')).replace(/\s+/g, ' ');
  // Build a caption from what is on screen right now; fall back to the given text if the pattern is missing.
  const live = async (re, fmt, fallback) => { const m = (await mainText()).match(re); if (!m) console.log('live caption fallback', String(re)); return m ? fmt(m) : fallback; };
  // In the Calendar day view, step forward until the given day is shown (the release and MV scenes use 20 Dec).
  const toDay = async (label) => {
    for (let i = 0; i < 3 && !(await mainText()).includes(label); i++) await click(page.getByRole('button', { name: 'Next', exact: true }), null, null, 600);
  };
  const waitText = (re, ms = 25000) => page.getByText(re).first().waitFor({ state: 'visible', timeout: ms }).catch(() => console.log('wait timeout', String(re)));
  const asUser = async (u) => { await page.evaluate((x) => { localStorage.setItem('console.user', x); localStorage.setItem('demo-user-set', '1'); }, u).catch(() => {}); };
  const editorType = async (lines) => {
    const ed = page.locator('.monaco-editor').first();
    await point(ed); await ed.click();
    await page.keyboard.press('Control+A'); await page.keyboard.press('Delete');
    for (let i = 0; i < lines.length; i++) {
      if (i) { await page.keyboard.press('Escape'); await page.keyboard.press('Enter'); }
      await page.keyboard.type(lines[i], { delay: 30 });
    }
  };
  const D = P.dag;
  // Dataset heat (chapter E, and segment H on its own): overview, grid, per-object table, cleanup candidates.
  const heatScene = async () => {
    const E = P.e;
    await go('/observability/heat', null, null, 200);
    await waitText(/Heat grid by schema/i);
    await sleep(800);
    await cap('Dataset heat: where the traffic goes', await live(/HOT ([\d,]+) .*?WARM ([\d,]+) .*?COOL ([\d,]+) .*?COLD ([\d,]+) .*?DORMANT ([\d,]+) .*?([\d,]+) objects, .*?\((\d+)%\) sits in cold or dormant/i,
      (m) => `${m[6]} tables, views and MVs rated by reads: ${m[1]} hot, ${m[2]} warm, ${m[3]} cool, ${m[4]} cold, ${m[5]} dormant. ${m[7]}% of the stored bytes sit in cold or dormant objects.`, E.heat_line)); await sleep(6500);
    await snap('heat', 900);
    await hover(page.getByText(/Heat grid by schema/i), 'A heat grid by schema: one square per table, view or MV, hottest first', await live(/(iceberg\.\w+) \d+ objects, [\d.]+ \w+, (\d+)% hot\/warm/,
      (m) => `${m[1]} is ${m[2]}% hot or warm. Click a square for details, a schema name to list it.`, 'Click a square for details, a schema name to list it.'), 4500);
    await click(page.getByRole('tab', { name: 'Datasets' }), null, null, 200);
    await waitText(/objects match/);
    await sleep(800);
    await cap('Per object: reads in 7, 30 and 90 days, distinct users and tools, last read and write', await live(/Owner Status iceberg\.(\S+) \w+ \w+ \w+ ([\d,]+) ([\d,]+) ([\d,]+) ([\d,]+) ([\d,]+)/,
      (m) => `The hottest, ${m[1]}: ${m[3]} reads in 30 days by ${m[5]} people from ${m[6]} tools.`, '')); await sleep(6000);
    await snap('heat datasets', 600);
    await click(page.getByRole('tab', { name: 'Cleanup candidates' }), null, null, 300);
    await waitText(/Safety check/);
    const idle = '60';  // the default idle_days, typed in so the field shows it
    await fill(page.getByLabel('Idle days'), idle);
    await sleep(1500);
    await snap('cleanup ' + idle, 900);
    await cap(`Cleanup candidates: nothing read in the last ${idle} days`, await live(/CANDIDATES ([\d,]+) SAFE TO DELETE ([\d,]+) BLOCKED ([\d,]+)/i,
      (m) => `${m[1]} candidates, ${m[2] === '0' ? `none passes every safety check: all ${m[3]} are blocked` : `${m[2]} pass every safety check, ${m[3]} are blocked`}. Only tables, views and MVs: no system or metadata tables.`, E.cleanup_line));
    await sleep(6500);
    await hover(page.getByText('written recently').first(), 'Why nothing is safe to drop yet: “written recently”',
      'Each of these was written in the last 7 days, when this demo was seeded. A write inside that grace period blocks a drop.', 6500);
    await fill(page.getByLabel('Name contains'), 'lineitem_legacy');
    await sleep(1200);
    await snap('cleanup legacy', 900);
    await cap('Each candidate is checked before anything is dropped', 'Blockers such as “written recently”, “dependents idle” and “registered consumer” keep it off the safe list.');
    await sleep(5500);
    await click(page.getByLabel('select iceberg.finance_raw.lineitem_legacy'), 'Select candidates, then deprecate, notify the owner, keep, or schedule a drop', 'Schedule drop only takes objects that pass every safety check, and creates a planned release instead of dropping now.', 1500);
    await hover(page.getByRole('button', { name: 'Notify owner' }), null, null, 5000);
  };

  if (SEG === 'H') {
    await page.goto(BASE + '/admin/catalogs', { waitUntil: 'networkidle', timeout: 30000 }).catch(() => {});
    await page.evaluate(() => localStorage.setItem('console.sidebar.collapsed', '1')).catch(() => {});
    await page.goto(BASE + '/admin/catalogs', { waitUntil: 'networkidle', timeout: 30000 }).catch(() => {});
    await mark(true); await sleep(1500);
    await heatScene();
    await mark(true); await sleep(1200);
  }


  if (SEG === 'A') {
    await card('Trino Console', 'An open, Starburst-style console and control plane on the stock <b>trinodb/trino:484</b> image. No fork, no plugins.<br><br>Use case: the Acme Retail daily revenue pipeline', 'Demo for Starburst', 6000);
    await go('/query', 'Query editor', 'SQL runs through the console API on Trino 484. Every query is captured by Trino’s built-in event listener.', 1500);
    try {
      await editorType(['SELECT * FROM iceberg.acme.exec_kpi LIMIT 20']);
      await click(page.getByRole('button', { name: /^run$/i }), 'Results from the exec KPI table', 'Built by the pipeline you will see next.', 5000);
    } catch (e) { console.log('editor', e.message); }
    await go(`/workflows/dags/${D}`, 'One SQL DAG replaces Airflow', 'Land facts, stage orders and line items, refresh 4 materialized views, then exec_kpi, which waits until all 4 are fresh.', 7000);
    await go(`/workflows/dags/${D}/runs/${P.healthy_run}`, 'A healthy run: every node succeeded, in dependency order', 'Click any node for its statements, errors and Trino query links.', 5000);
    await click(page.getByRole('tab', { name: /gantt/i }).or(page.getByText(/^Gantt$/)), 'Gantt view: what ran when, and what waited on what', '', 5500);
    await go('/workflows/mvs', 'The Acme pipeline’s five managed materialized views', 'Each refresh writes a new versioned table, then swaps the view. Readers never see half-written data.', 1200);
    await fill(page.getByPlaceholder(/filter/i), 'iceberg.acme');
    await snap('mvs acme', 900);
    await sleep(5000);
    await go('/workflows/calendar', null, null, 600);
    await choose(page.locator('select').filter({ hasText: 'all types' }), 'dag', 'Schedules on a calendar, filtered to DAGs', 'acme_daily_revenue runs daily at 06:00 UTC, next to the other DAGs. Overlaps and what runs next are visible at a glance.', 6000);
    await go('/observability/lineage?root=iceberg.acme.exec_kpi&up=3&down=1', 'Lineage, built automatically from Trino query events', 'exec_kpi and everything it is built from, with freshness and owning team on every node.', 7500);
    await go('/catalogs/iceberg/acme/exec_kpi', 'Every table shows when it last refreshed', 'Plus owner, health score and contacts. One click to subscribe to failures upstream.', 6500);
    await go('/insights/chargeback', null, null, 400);
    await click(page.getByLabel('Toggle sidebar'), null, null, 800);
    await snap('chargeback', 1400);
    await cap('Chargeback: this month’s cost per team, against its budget', `${P.cb_line}`);
    await sleep(7000);
    await hover(page.getByText(/^Idle capacity/i), 'Idle cluster capacity is not dropped: it is spread across teams', `${P.cb_idle}`, 6000);
    await click(page.getByLabel('Real users only'), null, null, 300);
    await waitText(/^platform$/); await sleep(500);
    await cap('Untick “Real users only” and the platform team appears', 'Platform covers the console’s service accounts and admins (crawlers, probes, refreshes). It is hidden from team bills by default.');
    await sleep(6000);
    await click(page.getByLabel('Real users only'), null, null, 300);
    await waitText(/Hiding internal teams/); await sleep(800);
    await click(page.getByRole('cell', { name: 'finance', exact: true }).or(page.getByText('finance', { exact: true })), null, null, 300);
    await waitText(/^hal\.books$/); await sleep(400);
    await cap('Click a team to drill down: finance, user by user', 'Queries, CPU time and data scanned per person, for the same month.');
    await sleep(6500);
    await snap('chargeback drill', 900);
  }

  if (SEG === 'B') {
    await card('Overnight, someone renames a column upstream', '<code style="font-size:19px">ALTER TABLE acme_src.supplier RENAME COLUMN acctbal TO account_balance</code><br><br>The 06:00 run hits it. What does the platform do?', 'Breaking it on purpose', 6500);
    await go('/observability/incidents', null, null, 600);
    await fill(page.getByPlaceholder(/catalog, schema or table/i), 'iceberg.acme', 50);
    await waitText(/Write to iceberg\.acme\.supplier_scorecard/); await sleep(600);
    await snap('incidents', 1400);
    await cap('Incidents open on their own, one per failure', 'Filtered to iceberg.acme: the failed write, the failed runs, the MV refresh failure and the SLA breach.');
    await sleep(6500);
    await click(page.getByRole('tab', { name: 'By team' }), null, null, 300);
    await snap('incidents by team', 1400);
    await cap('…and are routed to the owning team', await live(/Team All ((?:[a-z][\w-]* \(\d+\) ?)+)Search/,
      (m) => { const t = m[1].trim().split(/\) ?/).filter(Boolean).map((x) => x.replace(' (', ': ')); return t.length === 1 ? `All ${t[0].split(': ')[1]} go to ${t[0].split(': ')[0]}, the team that owns the DAG, the MVs and the tables.` : `By team: ${t.join(', ')}.`; },
      'Each incident carries the team that owns the DAG, the MV or the table.'));
    await sleep(6000);
    await go(`/workflows/dags/${D}/runs/${P.failed_run}`, 'The run: supplier_scorecard failed', 'exec_kpi is HELD instead of refreshing on partial data.', 4500);
    await click(page.locator('.react-flow__node').filter({ hasText: /mv_exec_kpi/ }), 'The hold explains itself', 'Which upstream failed, in which run, and why.', 6500);
    await snap('held node', 900);
    await go(`/workflows/jobs/runs/${P.failed_job_run}`, 'The exact error from Trino', 'Column cannot be resolved: the upstream rename. One click to the failing Trino query.', 7000);
    await go(`/workflows/mvs/${P.mv_supplier}`, 'Protection: the last good version keeps serving', 'The failed refresh never swapped the view, so dashboards still read correct data.', 7000);
    await snap('mv supplier', 600);
    await go('/observability/lineage?root=iceberg.acme.exec_kpi&up=3&down=1&broken=1', 'Broken-flows mode shows where the chain broke', 'Everything downstream of the failure is flagged.', 7000);
    await go('/reliability/table/iceberg.acme.supplier_scorecard', 'Reliability: SLA, checks and impact in one place', 'The freshness SLA has breached and the health score has dropped.', 7000);
    await snap('reliability', 900);
    await asUser('fiona.finance');
    await go('/observability/alerts', 'Fiona from finance was told, automatically', 'She subscribed to exec_kpi and everything upstream of it. The alert follows lineage.', 7000);
    await snap('alerts', 900);
    await go('/observability/subscriptions', 'Her subscriptions', 'No one had to know the dependency chain to get notified.', 5500);
    await asUser('admin');
  }

  if (SEG === 'C') {
    await card('The fix', 'Rename the column back, then press <b>Retry failed</b>.<br>Only the failed and held nodes run again.', 'Recovery', 5000);
    await go(`/workflows/dags/${D}/runs/${P.failed_run}`, 'Retry failed: the same run, now all green', 'supplier_scorecard and the held exec_kpi refreshed in order.', 7000);
    await snap('retried run', 900);
    await go('/catalogs/iceberg/acme/exec_kpi', null, null, 300);
    await waitText(/Last refreshed/);
    await cap('exec_kpi is fresh again', await live(/Last refreshed (\d+\s?\w+ ago)/, (m) => `Last refreshed ${m[1]}, by the retry. Readers moved to the new version in one swap.`,
      'Readers moved to the new version in one swap.'));
    await sleep(6000);
    await go('/observability/incidents', null, null, 600);
    await fill(page.getByPlaceholder(/catalog, schema or table/i), 'iceberg.acme', 50);
    await waitText(/No incidents|Nothing matches/); await sleep(600);
    await snap('incidents acme', 900);
    await cap('Incidents resolve on their own once data is fresh', await live(/INCIDENTS (\d+) OCCURRENCES \d+ OPEN (\d+)/,
      (m) => `Filtered to iceberg.acme: ${m[2]} open. Nobody closed them by hand: the successful retry resolved the failed write, the failed runs and the SLA breach.`,
      'Nothing on iceberg.acme is still open.'));
    await sleep(6500);
    await choose(page.locator('main select').first(), 'resolved', null, null, 300);
    await waitText(/Freshness SLA breached/, 15000);
    await sleep(800);
    await snap('incidents acme resolved', 900);
    await cap('Status “resolved”: the history stays', await live(/INCIDENTS (\d+) OCCURRENCES \d+ OPEN (\d+)/,
      (m) => `${m[1]} resolved incidents on iceberg.acme, from this break and from earlier runs of the scenario; ${m[2]} open.`, ''));
    await sleep(6000);
  }

  if (SEG === 'E') {
    const E = P.e;
    await card('Running a shared catalog', 'One platform engineer, one Trino, a shared catalog of 1,000+ ETL’d tables used by many teams and tools.<br>What is trustworthy, what is hot or dead, what changes are coming, and is it under version control?', 'Day-two operations', 6000);
    // (6) scale
    await page.goto(BASE + '/catalogs/iceberg/sales_mart', { waitUntil: 'networkidle', timeout: 30000 }).catch(() => {});
    await page.evaluate(() => localStorage.setItem('console.sidebar.collapsed', '1')).catch(() => {});
    await go('/catalogs/iceberg/sales_mart','The shared catalog: 24 raw, staging and mart schemas, over 1,000 tables and views', 'Here iceberg.sales_mart: sortable columns for tags, owner, last update, reads in 30 days, heat and health.', 6000);
    await snap('sales_mart', 500);
    await choose(page.locator('select').filter({ hasText: /Any heat/ }), /^hot/, 'Facets for certified, PII, tier and heat narrow it down', '', 300);
    await cap('Facets for certified, PII, tier and heat narrow it down', await live(/(\d+) of (\d+) objects/, (m) => `Heat = hot: ${m[1]} of the ${m[2]} objects in iceberg.sales_mart.`, E.sales_hot)); await sleep(4700);
    await choose(page.locator('select').filter({ hasText: /Any heat/ }), /^Any heat/, null, null, 300);
    await go(`/workflows/dags/${P.dbt_dag}/runs/${P.dbt_run}`, 'dbt models run as a DAG: shared_dbt_nightly, 03:00 UTC', 'Imported from the dbt project; the models live in iceberg.dbt_shared. The last run succeeded with 0 failed nodes.', 6500);
    await go('/observability/connectors', null, null, 600);
    await click(page.getByRole('tab', { name: 'Direct connections' }), null, null, 300);
    await waitText(/Heaviest federated queries/i);
    await choose(page.locator('main select').first(), '60', 'Direct connections: what federated queries pull from the source databases', 'Per JDBC catalog: queries, rows and bytes pulled, and how much was not pushed down.', 5500);
    await snap('direct', 1600);
    await toCard(/Protect the source/i, 'Protect the source: advice from the heaviest query shapes', 'Filters Trino could not push down, whole-table reads and roll-ups that pull every row; load by team and by client tool.', 6000);
    await hover(page.getByText(/Heaviest federated queries/i), 'The heaviest federated queries, each with a pushdown verdict', 'From EXPLAIN: “No predicate”, “Filter in Trino”, “Aggregation in Trino” or pushed down.', 5500);
    await go('/admin/catalogs', 'Every catalog: probe, failure rate, p95 and rows pulled from source in the last hour', 'iceberg.federated holds the views over src_pg and src_mysql (pg_orders, mysql_orders and more).', 6000);
    await snap('admin catalogs', 900);
    await heatScene();
    // (4) MV trust
    await go('/workflows/mvs', 'Every managed MV carries a trust verdict', 'Here “Trustworthy” or “Fresh (manual refresh only)”; an MV past its schedule or failing its refresh shows Stale or Failing. Plus last and next refresh.', 6500);
    await snap('mvs', 900);
    await go(`/workflows/mvs/${P.mv_15m}`, null, null, 600);
    await snap('mv 15m', 500);
    await cap('Can I trust iceberg.finance_mart.mv_revenue_15m right now?', 'The header answers: Trustworthy, when it last refreshed, and when the next refresh fires. Source snapshots stored vs head below.');
    await sleep(6500);
    await click(page.getByRole('tab', { name: 'Refresh history' }), 'Refresh history: every run with its duration and outcome', '', 3800);
    // (1) calendar filtered to MV cron schedules. Meanwhile warm the catalog-as-code drift cache (a full live
    // export takes ~25 s; the API caches it for 20 s), so the next scene opens without a long spinner.
    const warm = () => fetch(BASE + '/api/v1/catalog_as_code/drift', { headers: { 'X-Console-User': 'admin' } }).then((r) => r.json()).catch((e) => console.log('warm', e.message));
    await go('/workflows/calendar', null, null, 600);
    await click(page.getByRole('button', { name: 'day', exact: true }), null, null, 500);
    await toDay('Sun Dec 20, 2026');
    await choose(page.locator('select').filter({ hasText: 'all types' }), 'mv', null, null, 200);
    await waitText(/\d\d MV iceberg\.finance_mart\.mv_revenue_15m/, 30000); await sleep(400);
    const warming = warm();
    await cap('The Calendar, filtered to MV cron schedules (Sunday 20 December)', 'mv_revenue_15m every 15 minutes, mv_order_status_10m every 10, mv_pipeline_hourly every hour. “Up next” lists the next fires.'); await sleep(7500);
    await choose(page.locator('select').filter({ hasText: 'all types' }), /^all types$/, null, null, 300);
    await waitText(/shared_dbt_nightly/, 30000);
    await hover(page.getByText(/shared_dbt_nightly/), 'All types: the shared_dbt_nightly DAG fires at 03:00 among the MV refreshes', 'MV refreshes, DAGs, jobs, checks and releases on one timeline; red bands mark 3+ overlapping runs.', 6500);
    await mark(true); await warming; await mark(false);
    const warmDone = Date.now();
    // (2) catalog as code
    await cap('');
    await page.goto(BASE + '/admin/catalog-code', { waitUntil: 'domcontentloaded', timeout: 30000 }).catch(() => {});
    await waitText(/matches the last commit|differs from/, 60000);
    await cap('Catalog as code: the Iceberg catalog as JSON files in git', `${E.cac_line}`); await sleep(6500);
    await snap('cac', 500);
    await go('/query', 'Someone changes a shared table outside any release…', '', 600);
    try {
      await editorType(['ALTER TABLE iceberg.finance_raw.customer_daily ADD COLUMN demo_col2 varchar']);
      await click(page.getByRole('button', { name: /^run$/i }), 'Someone changes a shared table outside any release…', 'ALTER TABLE iceberg.finance_raw.customer_daily ADD COLUMN demo_col2 varchar', 4500);
    } catch (e) { console.log('alter', e.message); }
    // the API caches the live export for 20 s: make sure this check sees the change
    while (Date.now() - warmDone < 22000) await sleep(500);
    await cap('');
    await page.goto(BASE + '/admin/catalog-code', { waitUntil: 'domcontentloaded', timeout: 30000 }).catch(() => {});
    await sleep(600);
    await cap('Back on Catalog as code, the drift check runs', 'It compares all 1,131 objects with the live catalog, about 25 seconds (shortened here).');
    await sleep(2500);
    await mark(true);
    await page.getByRole('button', { name: 'Review changes' }).waitFor({ timeout: 90000 }).catch(() => console.log('no drift banner'));
    await mark(false);
    await click(page.getByRole('button', { name: 'Recheck' }), '…and it catches the change', 'The banner turns amber: the live catalog differs from the last commit in iceberg.finance_raw.customer_daily. Recheck confirms it.', 5500);
    await snap('drift', 400);
    await click(page.getByRole('button', { name: 'Review changes' }), 'Review changes: last commit vs the live catalog', '', 300);
    await waitText(/customer_daily\.table\.json/);
    await click(page.getByText('customer_daily.table.json').first(), 'The diff: + demo_col2 in iceberg/finance_raw/customer_daily.table.json', 'Unified view; the same diff side by side is one click away.', 5500);
    await click(page.getByRole('button', { name: 'Side by side' }), 'Side by side', '', 4000);
    await fill(page.getByLabel('Commit message'), 'finance_raw.customer_daily: add demo_col2', 25);
    await click(page.getByRole('button', { name: 'Export and commit' }), 'Export and commit', 'Writes the catalog to the git repo (shortened here).', 300);
    await mark(true);
    await page.getByRole('button', { name: 'Export and commit' }).waitFor({ timeout: 120000 }).catch(() => console.log('export not done'));
    await waitText(/add demo_col2/, 30000);
    await mark(false);
    await snap('after export', 700);
    await cap('The change is now a commit in the catalog’s history', 'finance_raw.customer_daily: add demo_col2, by admin. Each commit has a zip download.'); await sleep(5500);
    await click(page.locator('.cac-commit').first(), null, null, 300);
    await waitText(/"demo_col2"/);
    await cap('Click a commit in History to compare it with its parent', 'The new commit changes one object: + demo_col2 in customer_daily.'); await sleep(6500);
    await snap('cac history', 700);
    // (3) planned releases
    await go('/workflows/releases', null, null, 500);
    await click(page.getByRole('button', { name: /^scheduled/ }), 'Planned releases: catalog changes with a plan, impact and an apply window', 'Q1 reporting refresh is scheduled for 2026-12-20 06:00 UTC.', 4200);
    await go('/workflows/releases?id=2', 'Release #2: two steps, validated before the window', 'Add a column on supply_mart.lineitem_shipmode_mix_emea; replace the view finance_mart.lineitem_returns_by_flag_weekly.', 6500);
    await snap('release 2', 700);
    await click(page.getByRole('tab', { name: /^Impact/ }), null, null, 200);
    await waitText(/Owners:/);
    await click(page.getByRole('tab', { name: /^Impact/ }), 'Impact per object: reads in 7 and 30 days, owners and consumers', `${E.rel_impact}`, 7000);
    await snap('release 2 impact', 900);
    await click(page.getByRole('tab', { name: 'Diff' }), 'Diff: the exact before and after per object', 'Plus Timeline and Source tabs, and Unschedule or Apply now.', 4000);
    await go('/workflows/releases?id=1', 'An applied release keeps its rollback', 'Release #1 added a steward column. Roll back is one click.', 4500);
    await click(page.getByRole('button', { name: 'add column' }), 'Each applied step records how to undo it', '', 300);
    await snap('release 1', 900);
    await sleep(5500);
    await go('/workflows/calendar', null, null, 600);
    await click(page.getByRole('button', { name: 'day', exact: true }), null, null, 400);
    await toDay('Sun Dec 20, 2026');
    await choose(page.locator('select').filter({ hasText: 'all types' }), 'release', null, null, 200);
    await waitText(/Release #2/, 30000); await sleep(300);
    await cap('Scheduled releases are on the Calendar too', 'Sunday 20 December, 06:00 UTC: Release #2, Q1 reporting refresh.'); await sleep(5500);
    // (7) IntelliSense from others' usage
    await go('/query', 'The editor suggests joins from how other people query these tables', '', 600);
    try {
      await editorType(['SELECT *', 'FROM iceberg.product_mart.lineitem_supplier_sales_backfill l', 'JOIN iceberg.supply_stg.supplier_daily s ON ']);
      await sleep(900); await page.keyboard.press('Control+Space'); await sleep(2200);
      const sug = (await page.locator('.suggest-widget').innerText().catch(() => '')).replace(/\s+/g, ' ');
      const det = (await page.locator('.suggest-details').innerText().catch(() => '')).replace(/\s+/g, ' ');
      console.log(`[${stamp()}s] SCREEN suggest: ${sug.slice(0, 200)} || ${det.slice(0, 120)}`);
      const lab = (det.match(/used by \d+ people - \d+ queries/) || ['used by 15 people - 25 queries'])[0];
      await cap(`Ctrl+Space after ON: “${sug.split(' ')[0]} ${sug.split(' ')[1]} ${sug.split(' ')[2]}”`, `The top suggestion is the join other people use, labelled “${lab}”. Only tables you can read, only patterns 3+ people share.`);
      await sleep(7500);
      await page.keyboard.press('Escape');
    } catch (e) { console.log('suggest', e.message); }
    await go('/catalogs/iceberg/product_mart/lineitem_supplier_sales_backfill', null, null, 600);
    await click(page.getByRole('tab', { name: 'How others use this' }), null, null, 200);
    await waitText(/Commonly joined with/);
    await sleep(800);
    await cap('How others use this table', await live(/QUERIES \(90D\) ([\d,]+) PEOPLE ([\d,]+)/i,
      (m) => `lineitem_supplier_sales_backfill: ${m[1]} queries in 90 days by ${m[2]} people. Patterns used by fewer than 3 people are hidden.`, E.usage_line)); await sleep(6000);
    await snap('usage tab', 900);
    await scrollEl(page.getByRole('heading', { name: 'Commonly joined with' }), 'Commonly joined tables with their join keys, common filters, popular columns and top tools', 'Non-admins only see patterns over tables they may read.', 6500);
  }

  if (SEG === 'F') {
    // Each metric card: scroll to it, then caption it with the numbers read from the screen and the data source.
    // Park the real mouse at the right edge first: a chart that scrolls under it would show its tooltip.
    const lc = async (name, title, re, fmt, fallback, hold = 5000) => {
      await page.mouse.move(W - 3, H / 2);
      await toCard(name, null, null, 200);
      await cap(title, re ? await live(re, fmt, fallback) : fallback); await sleep(hold);
    };
    const QE = 'Source: query events from Trino’s HTTP event listener.';
    await card('Operating the platform', 'One dashboard for the query plane, the cluster, governance and where they meet.<br>Query metrics come from Trino’s HTTP event listener; capacity from cluster samples.', 'Operations', 6000);
    await go('/observability/platform-metrics?tab=query&days=30', null, null, 400);
    await waitText(/Failure rate and top error codes/);
    await snap('pm query', 300);
    await cap('Platform metrics, 30-day window', 'Four tabs: Query plane, Capacity plane, Governance and platform, Cross-plane.');
    await sleep(4500);
    await lc('Failure rate and top error codes', 'Failure rate and top error codes', /FAILURE RATE ([\d.]+%) ([\d,]+) of ([\d,]+) queries.*?% ([A-Z][A-Z_]{4,}) ([\d,]+) /,
      (m) => `${m[1]} of queries failed in 30 days (${m[2]} of ${m[3]}); the top code is ${m[4]} (${m[5]}). ${QE}`, QE, 5500);
    await lc('Queue wait p50', 'Queue wait p50 / p95 / p99', /P50 ([\d.]+\s?\w+) P95 ([\d.]+\s?\w+) P99 ([\d.]+\s?\w+)/,
      (m) => `p50 ${m[1]}, p95 ${m[2]}, p99 ${m[3]}: this demo cluster barely queues. From a log-bucket histogram of queued time per query event.`, QE);
    await lc('Planning versus execution', 'Planning versus execution time', /PLANNING ([\d.]+\s?\w+) ([\d.]+%) of plan \+ run EXECUTION ([\d.]+\s?\w+)/,
      (m) => `Mean per query: ${m[1]} analysing and planning (${m[2]} of plan + run), ${m[3]} executing. From the timings in each query event.`, QE);
    await toCard('CPU and scan cost', null, null, 200);
    await click(page.getByRole('button', { name: 'by team', exact: true }), null, null, 600);
    await toCard('CPU and scan cost', 'CPU and scan cost by user, team or Trino group', 'Here by team, using the teams mapping rules. CPU seconds and bytes scanned per query event.', 5000);
    await lc('Scan efficiency', 'Scan efficiency: bytes scanned per row returned', /Overall: ([\d.]+) B scanned per row returned/,
      (m) => `Overall ${Math.round(Number(m[1]))} bytes per row returned, ranked by user. A high ratio means filters or partitions are not pruning.`, QE);
    await lc('Write footprint', 'Write footprint: bytes and rows written, by output table and team', /([\d.]+ [KMGT]?B) written in the window/,
      (m) => `${m[1]} written in 30 days, led by the Acme pipeline’s landing tables. From the output statistics of finished queries.`, QE);
    await lc('Table heat and dead tables', 'Table heat and dead tables', /DORMANT (\d+) ([\d.]+ [KMGT]?B) dead table/,
      (m) => `Hot to dormant by recent reads, and the biggest dead tables: ${m[1]} dormant objects hold ${m[2]}.`, 'Hot to dormant by recent reads, and the biggest dead tables.');
    await lc('View dependency usage', 'View dependency usage: how often each view is read, and the base tables behind it', /([\d,]+) views in lineage/,
      (m) => `${m[1]} views in lineage. Reads from query events, dependencies from lineage.`, QE);
    await lc('Repeated queries', 'Repeated queries: result-cache and MV candidates', null, null,
      'Same-fingerprint queries ranked by the CPU a cache or materialized view would save, with run and user counts.', 5500);
    await lc('Client and driver adoption', 'Client and driver adoption', null, null,
      'Queries and users per client tool (the source field: Tableau, Superset, Jupyter, Power BI, Metabase, Airflow, Looker) and per driver and version (the user agent).', 5500);
    await lc('Memory pressure and spill', 'Memory pressure and spill', /LARGEST QUERY PEAK ([\d.]+ [KMGT]?B) ([\d.]+%) of ([\d.]+ [KMGT]?B) heap SPILL EVENTS (\d+)/,
      (m) => `Largest query peak ${m[1]}, ${m[2]} of the ${m[3]} heap; ${m[4]} spill events. Peak memory per query event.`, QE);
    await click(page.getByRole('tab', { name: 'Capacity plane' }), null, null, 300);
    await waitText(/Concurrency heat map/);
    await snap('pm capacity', 300);
    await cap('Capacity plane: sampled from the coordinator and system.runtime', 'Cards marked “seeded history” include 30 days of simulated samples, drawn dashed, next to the live hours.');
    await sleep(5500);
    await lc('CPU utilisation', 'CPU utilisation (seeded history)', /MEAN ([\d.]+%) PEAK ([\d.]+%) HOURS ABOVE 80% (\d+)/,
      (m) => `Coordinator process CPU from /v1/status, per hour: mean ${m[1]}, peak ${m[2]}, ${m[3]} hours above 80%.`, '');
    await lc('Node churn', 'Node churn (seeded history)', /WORKERS NOW (\d+) JOINS (\d+) LEAVES (\d+)/,
      (m) => `Active workers per hour from system.runtime.nodes: ${m[1]} now, ${m[2]} joins and ${m[3]} leaves in 30 days.`, '');
    await lc('Heap and query-memory headroom', 'Heap and query-memory headroom (seeded history)', /PEAK HEAP USED ([\d.]+%) headroom ([\d.]+%) LARGEST QUERY PEAK ([\d.]+ [KMGT]?B)/,
      (m) => `Peak JVM heap used ${m[1]} (headroom ${m[2]}); largest single-query peak ${m[3]}.`, '');
    await lc('Autoscale lag', 'Autoscale lag (seeded history)', /EPISODES (\d+) MEAN LAG ([\d.]+ \w+) HOURS WITH A QUEUE (\d+)/,
      (m) => `Queries queued while the node count stayed flat: ${m[1]} episodes, mean scale-up lag ${m[2]}, ${m[3]} hours with a queue.`, '', 5500);
    await lc('Resource-group saturation', 'Resource-group saturation (seeded history)', /prod (\d+) \/ (\d+) (\d+%)/,
      (m) => `Peak running and queued queries per resource group against its hard limits: prod peaked at ${m[1]} of ${m[2]} (${m[3]}). From system.runtime.queries samples.`, '', 5500);
    await lc('Concurrency heat map', 'Concurrency heat map (seeded history)', /Busiest slot: (\w+ [\d:]+) with ([\d.]+) running on average/,
      (m) => `Mean running queries by weekday and hour. Busiest slot: ${m[1]}, ${m[2]} running on average.`, '');
    await click(page.getByRole('tab', { name: 'Governance and platform' }), null, null, 300);
    await waitText(/Discovery and retention volume/);
    await snap('pm gov', 300);
    await lc('Access-denied rate', 'Access-denied rate: Trino denials and the console’s own refusals',
      /DENIED \(ALL\) ([\d,]+) ([\d.]+%) of gated actions USERS DENIED ([\d,]+) DENIED QUERIES ([\d,]+) [\d.]+% of queries API 403 ([\d,]+) WRITE-GUARD 422 ([\d,]+) API 401 ([\d,]+)/,
      (m) => `${m[1]} denials in 30 days (${m[2]} of gated actions) from ${m[3]} users: ${m[5]} API 403s, ${m[6]} writes outside a team’s grants (422), ${m[7]} 401s. ${m[4]} denied Trino queries: this demo Trino runs without access control.`, '', 7000);
    await snap('pm denied', 2600);
    await hover(page.getByText(/^(POST|GET|PUT|PATCH|DELETE) \/api\//).first(), 'Who was denied, and where', await live(/([a-z]+\.[a-z]+) (\d+) .*?(POST|GET|PUT|PATCH|DELETE) (\/api\/\S+) (\d+)/,
      (m) => `Most denied user: ${m[1]} (${m[2]}). Top endpoint: ${m[3]} ${m[4]} with ${m[5]}. From the console’s access-event record, written by the request middleware.`, ''), 6000);
    await lc('Grant and role churn', 'Grant and role churn (seeded history)', /CHANGES IN WINDOW (\d+)/,
      (m) => `Changes to workflow grants, team members and team mappings, found by snapshot diff: ${m[1]} in 30 days.`, '');
    await lc('Worksheet usage', 'Worksheet usage', /SAVED QUERIES (\d+) (\d+) shared EDITOR RUNS (\d+)/,
      (m) => `Saved and shared queries per owner, and query-editor runs per user and team: ${m[3]} editor runs, ${m[1]} saved queries.`, '', 4500);
    await lc('Job and DAG reliability', 'Job and DAG reliability', /JOB SUCCESS ([\d.]+%) (\d+) runs, (\d+) retries DAG SUCCESS ([\d.]+%) (\d+) runs MEAN TIME TO RECOVER ([\d.]+ \w+)/,
      (m) => `Jobs ${m[1]} successful over ${m[2]} runs, DAGs ${m[4]} over ${m[5]}; mean time from a failure to the next success ${m[6]}. Least reliable: supplier_scorecard, the break from chapter 2.`, '');
    await lc('Discovery and retention volume', 'Schema-discovery and retention volume', /INTERNAL QUERIES ([\d,]+) CATALOG OBJECTS CRAWLED ([\d,]+).*?EVENT RETENTION (\d+ d) ([\d,]+) events kept/,
      (m) => `${m[1]} console-internal queries (crawls, samplers, probes), ${m[2]} catalog objects crawled, ${m[4]} events kept under ${m[3]} retention.`, '');
    await click(page.getByRole('tab', { name: 'Cross-plane' }), null, null, 300);
    await waitText(/Denied, then retried/);
    await snap('pm cross', 300);
    await lc('Queue time and failures against cluster load', 'Queue time and failures against cluster load (seeded history)', /(\d+) of (\d+) hours have cluster load samples/,
      (m) => `Hourly p95 queue wait and failed queries on the same axis as cluster CPU; cluster load in seeded hours is simulated.`, '', 5500);
    await lc('Cost per resource group by hour', 'Cost per resource group by hour', /TOTAL IN WINDOW (\$[\d.]+) GLOBAL (\$[\d.]+)/,
      (m) => `Query cost (cost model rates, before idle capacity) per resource group and hour: ${m[1]} in 30 days, all in the global group.`, '');
    await page.mouse.move(W - 3, H / 2);
    await toCard('Denied, then retried', null, null, 300);
    const win = await page.locator('main select').evaluateAll((els) => { const s = els.find((e) => [...e.options].some((o) => /minutes/.test(o.text))); return s ? s.options[s.selectedIndex].text : ''; }).catch(() => '');
    await snap('pm retried', 2600);
    await cap(`Denied, then retried${win ? ` (${win.replace(/ minutes$/, '-minute')} window)` : ''}`, await live(/DENIED (\d+) \d+ API USERS DENIED (\d+) USERS DENIED, THEN RETRIED (\d+) (\d+) then succeeded RETRIED (\d+) (\d+%) RETRY SUCCEEDED (\d+) MEDIAN TIME TO RETRY ([\d.]+\s?\w+)/,
      (m) => `${m[1]} denials; ${m[5]} were retried (${m[6]}) by the same user on the same endpoint and ${m[7]} then succeeded, median ${m[8]} to retry. ${m[2]} users denied, ${m[3]} retried, ${m[4]} succeeded after retrying.`, ''));
    await sleep(7000);
  }

  if (SEG === 'D') {
    await card('Protections', 'What stops bad changes before they hurt anyone', 'Guardrails', 4000);
    await go('/sql/lint', 'Risky SQL is flagged before it runs', '', 1200);
    try {
      const ta = page.locator('textarea').first(); await point(ta); await ta.click();
      await page.keyboard.type('DELETE FROM iceberg.acme.stg_orders', { delay: 35 });
      await click(page.getByRole('button', { name: /validate/i }), 'Risky SQL is flagged before it runs', 'DELETE without WHERE is caught by a dry run (Trino EXPLAIN). Nothing is scanned or written.', 6500);
    } catch (e) { console.log('lint', e.message); }
    await go('/admin/workflow-permissions', 'Teams can only write where they hold a grant', 'A job that writes outside its team’s grants is rejected at save time.', 6000);
    await snap('grants', 600);
    await go('/governance/sensitive-reads', null, null, 300);
    await waitText(/Top users by rows read/); await sleep(800);
    await cap('Reads of PII-tagged columns are tracked', await live(/READS ([\d,]+) QUERIES ([\d,]+) USERS ([\d,]+) ROWS READ ([\d.,]+K?)/i,
      (m) => `${m[1]} reads of tagged columns in ${m[2]} queries by ${m[3]} users in the last 30 days, ${m[4]} rows: by user, by tool and by column, from the event listener.`, 'By user, tool and rows read, from the event listener.')); await sleep(6500);
    await snap('sensitive', 600);
    await go('/admin/rollouts', 'Connector config rolls out through a canary', 'Rollout 27 (orders_pg) hit a 100% error rate in its watch window and rolled back automatically. No cluster restart.', 7000);
    await snap('rollouts', 600);
    await go('/data/pods', 'Starkey sidecar pods: status, served tables and snapshot lag', 'Apps get a local DuckDB with a read-only or read-write connection to Trino. Masks and row filters apply when a pod loads.', 6500);
    await card('Trino Console + Starkey', 'Stock Trino 484, no fork. Every feature talks to Trino through interfaces it already ships:<br>the event listener, dynamic catalogs and the client API.<br><br>github.com/javaids33/starburst-demo', 'Thank you', 6500);
  }

  await cap('');
  console.log(`[${stamp()}s] END`);
  const v = page.video();
  await page.close(); await ctx.close();
  await v.saveAs(`/work/seg_${SEG}.webm`);
  await browser.close();
  console.log('saved seg_' + SEG);
})();
