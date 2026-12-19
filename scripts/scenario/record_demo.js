// Records one chapter of the Trino Console demo. Usage: node record.js <A|B|C|D>  (params in /work/params.json)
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

  const cap = (t, s) => page.evaluate(([a, b]) => window.__cap && window.__cap(a, b), [t, s || '']).catch(() => {});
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
  const card = async (title, sub, foot, hold = 4200) => {
    await page.setContent(`<html><body style="margin:0;height:100vh;display:grid;place-items:center;background:#0f1522;color:#fff;font-family:'Segoe UI',Arial,sans-serif">
      <div style="text-align:center;max-width:980px;padding:0 40px"><div style="font-size:15px;letter-spacing:.14em;text-transform:uppercase;color:#7096ff;margin-bottom:18px">${foot || 'Trino Console demo'}</div>
      <div style="font-size:44px;font-weight:700;line-height:1.2">${title}</div><div style="font-size:21px;color:#b9c4d8;margin-top:18px;line-height:1.45">${sub || ''}</div></div></body></html>`);
    await sleep(hold);
  };
  const asUser = async (u) => { await page.evaluate((x) => { localStorage.setItem('console.user', x); localStorage.setItem('demo-user-set', '1'); }, u).catch(() => {}); };
  const D = P.dag;

  if (SEG === 'A') {
    await card('Trino Console', 'An open, Starburst-style console and control plane on the stock <b>trinodb/trino:484</b> image. No fork, no plugins.<br><br>Use case: the Acme Retail daily revenue pipeline', 'Demo for Starburst', 6000);
    await go('/query', 'Query editor', 'SQL runs through the console API on Trino 484. Every query is captured by Trino’s built-in event listener.', 1500);
    try {
      await click(page.locator('.monaco-editor'), null, null, 300);
      await page.keyboard.press('Control+A'); await page.keyboard.press('Delete');
      await page.keyboard.type('SELECT * FROM iceberg.acme.exec_kpi LIMIT 20', { delay: 35 });
      await click(page.getByRole('button', { name: /^run$/i }), 'Results from the exec KPI table', 'Built by the pipeline you will see next.', 5000);
    } catch (e) { console.log('editor', e.message); }
    await go(`/workflows/dags/${D}`, 'One SQL DAG replaces Airflow', 'Land facts, stage orders and line items, refresh 4 materialized views, then exec_kpi, which waits until all 4 are fresh.', 7000);
    await go(`/workflows/dags/${D}/runs/${P.healthy_run}`, 'A healthy run: every node succeeded, in dependency order', 'Click any node for its statements, errors and Trino query links.', 5000);
    await click(page.getByRole('tab', { name: /gantt/i }).or(page.getByText(/^Gantt$/)), 'Gantt view: what ran when, and what waited on what', '', 5500);
    await go('/workflows/mvs', 'Five managed materialized views', 'Each refresh writes a new versioned table, then swaps the view. Readers never see half-written data.', 1500);
    try { const f = page.getByPlaceholder(/filter/i).first(); await point(f); await f.click(); await page.keyboard.type('acme', { delay: 60 }); await sleep(5500); } catch (e) { console.log('mv filter', e.message); }
    await go('/workflows/calendar', 'Schedules on a calendar', 'The pipeline runs daily at 06:00 UTC. Overlaps and what runs next are visible at a glance.', 5500);
    await go('/observability/lineage?root=iceberg.acme.exec_kpi&up=3&down=1', 'Lineage, built automatically from Trino query events', 'exec_kpi and everything it is built from, with freshness and owning team on every node.', 7500);
    await go('/catalogs/iceberg/acme/exec_kpi', 'Every table shows when it last refreshed', 'Plus owner, health score and contacts. One click to subscribe to failures upstream.', 6500);
    await go('/insights/chargeback', 'Cost by team, every month', 'Compute cost allocated by query, user and team, with idle capacity shown separately.', 6000);
  }

  if (SEG === 'B') {
    await card('Overnight, someone renames a column upstream', '<code style="font-size:19px">ALTER TABLE acme_src.supplier RENAME COLUMN acctbal TO account_balance</code><br><br>The 06:00 run hits it. What does the platform do?', 'Breaking it on purpose', 6500);
    await go('/observability/incidents', 'An incident opens and is routed to the owning team', 'The failed write is attributed to its table, its owner (data-eng) and the run that caused it.', 6500);
    await go(`/workflows/dags/${D}/runs/${P.failed_run}`, 'The run: supplier_scorecard failed', 'exec_kpi is HELD instead of refreshing on partial data.', 4500);
    await click(page.getByText(/exec_kpi/i).last(), 'The hold explains itself', 'Which upstream failed, in which run, and why.', 6500);
    await go(`/workflows/jobs/runs/${P.failed_job_run}`, 'The exact error from Trino', 'Column cannot be resolved: the upstream rename. One click to the failing Trino query.', 7000);
    await go(`/workflows/mvs/${P.mv_supplier}`, 'Protection: the last good version keeps serving', 'The failed refresh never swapped the view, so dashboards still read correct data.', 7000);
    await go('/observability/lineage?root=iceberg.acme.exec_kpi&up=3&down=1&broken=1', 'Broken-flows mode shows where the chain broke', 'Everything downstream of the failure is flagged.', 7000);
    await go('/reliability/table/iceberg.acme.supplier_scorecard', 'Reliability: SLA, checks and impact in one place', 'The freshness SLA has breached and the health score has dropped.', 7000);
    await asUser('fiona.finance');
    await go('/observability/alerts', 'Fiona from finance was told, automatically', 'She subscribed to exec_kpi and everything upstream of it. The alert follows lineage.', 7000);
    await go('/observability/subscriptions', 'Her subscriptions', 'No one had to know the dependency chain to get notified.', 5500);
    await asUser('admin');
  }

  if (SEG === 'C') {
    await card('The fix', 'Rename the column back, then press <b>Retry failed</b>.<br>Only the failed and held nodes run again.', 'Recovery', 5000);
    await go(`/workflows/dags/${D}/runs/${P.failed_run}`, 'Retry failed: the same run, now all green', 'supplier_scorecard and the held exec_kpi refreshed in order.', 7000);
    await go('/catalogs/iceberg/acme/exec_kpi', 'exec_kpi is fresh again', 'Refreshed moments ago. Readers moved to the new version in one swap.', 6000);
    await go('/observability/incidents', 'Incidents resolve on their own once data is fresh', '', 1200);
    try {
      const sel = page.locator('select').first();
      const val = await sel.evaluate((el) => { const o = [...el.options].find((x) => /^(all|any)$/i.test(x.text.trim())) || [...el.options].find((x) => /resolved/i.test(x.text)); return o ? o.value : null; });
      if (val !== null) { await point(sel); await sel.selectOption(val); }
      const obj = page.getByPlaceholder(/catalog, schema or table/i).first(); await point(obj); await obj.click();
      await page.keyboard.type('iceberg.acme', { delay: 50 }); await page.waitForLoadState('networkidle').catch(() => {}); await sleep(800);
      await cap('Incidents resolve on their own once data is fresh', 'Every Acme incident from the break (failed write, held run, SLA breach) is now resolved. Nothing is still open.');
      await sleep(6500);
    } catch (e) { console.log('incident filter', e.message.slice(0, 80)); await sleep(4000); }
  }

  if (SEG === 'D') {
    await card('Protections', 'What stops bad changes before they hurt anyone', 'Guardrails', 4000);
    await go('/sql/lint', 'Risky SQL is flagged before it runs', '', 1200);
    try {
      const ta = page.locator('textarea').first(); await point(ta); await ta.click();
      await page.keyboard.type('DELETE FROM iceberg.acme.stg_orders', { delay: 35 });
      await click(page.getByRole('button', { name: /validate/i }), 'Risky SQL is flagged before it runs', 'DELETE without WHERE, dry-run validation and estimated rows, before anything touches Trino.', 6500);
    } catch (e) { console.log('lint', e.message); }
    await go('/admin/workflow-permissions', 'Teams can only write where they hold a grant', 'A job that writes outside its team’s grants is rejected at save time.', 6000);
    await go('/governance/sensitive-reads', 'Reads of PII-tagged columns are tracked', 'By user, tool and rows read, and flagged when tagged data feeds a wider audience.', 6500);
    await go('/admin/rollouts', 'Connector config rolls out through a canary', 'Errors during the watch window roll the catalog back automatically. No cluster restart.', 6000);
    await go('/data/pods', 'Starkey sidecars report in', 'Apps get a local DuckDB with a read-only or read-write connection to Trino. Masks and row filters apply when a pod loads.', 6500);
    await card('Trino Console + Starkey', 'Stock Trino 484, no fork. Every feature talks to Trino through interfaces it already ships:<br>the event listener, dynamic catalogs and the client API.<br><br>github.com/javaids33/starburst-demo', 'Thank you', 6500);
  }

  await cap('');
  const v = page.video();
  await page.close(); await ctx.close();
  await v.saveAs(`/work/seg_${SEG}.webm`);
  await browser.close();
  console.log('saved seg_' + SEG);
})();
