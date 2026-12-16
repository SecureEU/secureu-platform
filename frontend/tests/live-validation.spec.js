import { test, expect } from '@playwright/test';
import fs from 'fs';
import path from 'path';

// Browser-level validation of a live deployment carrying real scan results and
// real SIEM alerts.
//
// The point of this suite is not that the pages load - authenticated-tour.spec
// already covers that. It is that what the pages *render* matches what the
// backends actually hold: a scan the API reports as finished with 21 open ports
// must show "finished" and 21 in the table, and the SIEM page must show the
// alerts the manager returns rather than an empty shell.
//
//   PLAYWRIGHT_BASE_URL=http://172.16.204.231:3000 \
//   PENTEST_API=http://172.16.204.231:3001 \
//   npx playwright test tests/live-validation.spec.js --workers=1

const EMAIL = process.env.TOUR_EMAIL || 'admin@secur-eu.test';
const PASSWORD = process.env.TOUR_PASSWORD || 'SecurEU-Admin-2026!';
const PENTEST_API = process.env.PENTEST_API || 'http://172.16.204.231:3001';
const SHOTS = path.resolve('printscreens/live-validation');

// Count the open ports in a scan document the same way the Scans table does,
// so a mismatch means the UI is wrong rather than that the two count
// differently.
function apiPortCount(scan) {
  const host = scan?.ndata?.nmap?.host;
  const countOne = (h) => {
    const p = h?.ports?.port;
    if (Array.isArray(p)) return p.length;
    return p ? 1 : 0;
  };
  if (Array.isArray(host)) return host.reduce((n, h) => n + countOne(h), 0);
  return countOne(host);
}

test.describe('Live deployment renders real results', () => {
  test.describe.configure({ mode: 'serial' });
  test.setTimeout(120000);

  let context;
  let page;
  let token;
  let launchedScanName;
  let launchedScanId;

  // Drives the wizard end to end and records what /scan/create answered, so the
  // id assertion and the "it actually ran" assertion can be separate tests
  // without filling the wizard in twice.
  async function openWizardAndLaunch(p, name) {
    await p.goto('/offsec/pentest/scans');
    await p.waitForLoadState('domcontentloaded');
    await p.getByRole('button', { name: /New Scan/i }).click();
    const modal = p.locator('div.fixed.inset-0').filter({ hasText: 'Create New Scan' }).first();
    await expect(modal).toBeVisible();
    await modal.getByText('Network Scan', { exact: true }).click();
    await modal.getByRole('button', { name: 'Continue' }).click();
    await modal.locator('input[name="name"]').fill(name);
    await modal.locator('input[name="target"]').fill('172.21.0.3');
    await modal.getByText('Vulnerability Scan', { exact: true }).click();
    await modal.getByRole('button', { name: 'Continue' }).click();
    await expect(modal.getByText('Review & Launch')).toBeVisible();
    await modal.getByText('Aggressive', { exact: true }).click();
    const [created] = await Promise.all([
      p.waitForResponse((r) => r.url().includes('/scan/create') && r.request().method() === 'POST', { timeout: 30000 }),
      modal.getByRole('button', { name: /Launch Scan/i }).click(),
    ]);
    expect(created.status(), 'wizard create call').toBe(200);
    const body = await created.json().catch(() => ({}));
    launchedScanId = body.id || body.scan_id || body._id || null;
    return body;
  }

  test.beforeAll(async ({ browser }) => {
    fs.mkdirSync(SHOTS, { recursive: true });
    context = await browser.newContext({ ignoreHTTPSErrors: true });
    page = await context.newPage();
  });

  test.afterAll(async () => { await context?.close(); });

  test('signs in as an administrator', async () => {
    await page.goto('/login');
    await page.waitForLoadState('domcontentloaded');
    await page.fill('#email', EMAIL);
    await page.fill('#password', PASSWORD);
    await Promise.all([
      page.waitForResponse((r) => r.url().includes('/api/v1/auth/login') && r.request().method() === 'POST'),
      page.click('button[type="submit"]'),
    ]);
    await expect
      .poll(() => page.evaluate(() => window.localStorage.getItem('accessToken')), { timeout: 15000 })
      .toBeTruthy();
    token = await page.evaluate(() => window.localStorage.getItem('accessToken'));
    const role = JSON.parse(Buffer.from(token.split('.')[1], 'base64').toString()).role;
    expect(role).toBe('admin');
  });

  test('the scans table matches the pentest API row for row', async () => {
    const res = await page.request.get(`${PENTEST_API}/scans`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    expect(res.status()).toBe(200);
    const scans = await res.json();
    expect(Array.isArray(scans)).toBeTruthy();

    // Only the scans this validation created: names are "<target>_<timestamp>".
    const mine = scans.filter((s) => /^172\.21\.0\.[34]_/.test(s.name || ''));
    expect(mine.length, 'validation scans present in the API').toBeGreaterThan(0);

    await page.goto('/offsec/pentest/scans');
    await page.waitForLoadState('networkidle');
    await expect(page.locator('th', { hasText: 'Scan Name' }).first()).toBeVisible();
    // The table paginates at 10 rows; show every scan so a missing row means
    // the UI dropped it rather than that it is on page two.
    await page.locator('select').first().selectOption('50');

    // Scan names are not unique - the wizard happily creates six scans called
    // "ui-wizard-check" - so a row cannot be found by name alone. Matching with
    // .first() paired a finished scan's API document against an unrelated
    // created row and reported a mismatch that was not one. Compare instead the
    // multiset of (status, open-port count) the API holds for a name against the
    // multiset the table renders under it.
    const mismatches = [];
    const byLabel = new Map();
    for (const scan of mine) {
      const label = scan.scan_name || scan.name;
      if (!byLabel.has(label)) byLabel.set(label, []);
      byLabel.get(label).push(scan);
    }

    for (const [label, scansForLabel] of byLabel) {
      const rows = page.locator('tbody tr').filter({ hasText: label });
      const rowCount = await rows.count();
      if (rowCount !== scansForLabel.length) {
        mismatches.push(`${label}: API has ${scansForLabel.length} scan(s), table renders ${rowCount} row(s)`);
        continue;
      }

      // The port cell lists the first three ports then "+N more", so a row
      // carries its full count only as chips + N.
      const rendered = [];
      for (let i = 0; i < rowCount; i++) {
        const text = (await rows.nth(i).innerText()).replace(/\s+/g, ' ');
        const more = Number((text.match(/\+(\d+) more/) || [])[1] || 0);
        const chips = (text.match(/\b\d+\/[a-z-]+\b/g) || []).length;
        const status = ['finished', 'running', 'created', 'failed'].find((st) => text.includes(st)) || 'unknown';
        rendered.push(`${status}|${chips + more}`);
      }
      const expected = scansForLabel.map((scan) => `${scan.status || 'unknown'}|${apiPortCount(scan)}`);

      rendered.sort();
      expected.sort();
      if (rendered.join(', ') !== expected.join(', ')) {
        mismatches.push(`${label}: table shows [${rendered.join(', ')}], API holds [${expected.join(', ')}]`);
      }
    }
    await page.screenshot({ path: `${SHOTS}/scans-table.png`, fullPage: true });
    expect(mismatches, mismatches.join('\n')).toEqual([]);
  });

  test('a scan can be created through the new-scan wizard', async () => {
    await page.goto('/offsec/pentest/scans');
    await page.waitForLoadState('networkidle');
    await page.getByRole('button', { name: /New Scan/i }).click();

    // Scope every click to the dialog. The page behind it carries a "Network
    // Scans" stats card that matches the same text and sits under the overlay,
    // so an unscoped click retries against an element it can never reach.
    const modal = page.locator('div.fixed.inset-0').filter({ hasText: 'Create New Scan' }).first();
    await expect(modal).toBeVisible();

    // Step 1 - scan type.
    await modal.getByText('Network Scan', { exact: true }).click();
    await modal.getByRole('button', { name: 'Continue' }).click();

    // Step 2 - identity, target and the nmap profile. Pick the CVE card
    // explicitly: its mapping to network_scan_type=vulners is exactly what
    // drifts between the UI's identifiers and the runner's.
    await modal.locator('input[name="name"]').fill('ui-wizard-check');
    await modal.locator('input[name="target"]').fill('172.21.0.3');
    await modal.getByText('Vulnerability Scan', { exact: true }).click();
    await modal.getByRole('button', { name: 'Continue' }).click();

    // Step 3 - review and speed.
    await expect(modal.getByText('Review & Launch')).toBeVisible();
    await modal.getByText('Aggressive', { exact: true }).click();

    const [created] = await Promise.all([
      page.waitForResponse((r) => r.url().includes('/scan/create') && r.request().method() === 'POST', { timeout: 30000 }),
      modal.getByRole('button', { name: /Launch Scan/i }).click(),
    ]);
    expect(created.status(), 'wizard create call').toBe(200);
    const sent = JSON.parse(created.request().postData() || '{}');
    expect(sent.scan_type).toBe('network');
    expect(sent.network_scan_type).toBe('vulners');
    expect(sent.scan_speed).toBe('fast');
    expect(sent.target).toBe('172.21.0.3');
    await page.screenshot({ path: `${SHOTS}/wizard-created.png`, fullPage: true });
  });

  // GET /scans had no projection: it returned every scan's whole nmap document,
  // 4.57 MB for 24 of them, one scan alone accounting for 2.56 MB. The scans
  // table reads only riskdesc, @portid, @state, @name and the top-level fields -
  // never the vulners script output, the service fingerprints or ZAP's per-alert
  // instances, which are nearly all of that weight. The page downloaded the lot
  // before it could render a row, which over a 39 KB/s link is ~2 minutes and is
  // why this suite started timing out. /scans/:id still serves the full document
  // for the detail view.
  test('the scans list is a summary, not every scan in full', async () => {
    const res = await page.request.get(`${PENTEST_API}/scans`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    expect(res.status()).toBe(200);
    const body = await res.text();
    expect(body.length, 'list payload should not carry full scan documents').toBeLessThan(100_000);
    for (const heavy of ['"script"', '@servicefp', '"instances"', '"solution"', '"scaninfo"', 'extraports']) {
      expect(body, `${heavy} has no reader in the list view`).not.toContain(heavy);
    }

    // ...and it must still carry everything the table actually draws.
    const scans = JSON.parse(body);
    const withPorts = scans.find((s) => s.ndata?.nmap?.host);
    expect(withPorts, 'a finished network scan must still expose its ports').toBeTruthy();
    const host = [].concat(withPorts.ndata.nmap.host)[0];
    const port = [].concat(host.ports?.port ?? [])[0];
    expect(port?.['@portid'], 'port id survives the projection').toBeTruthy();
    expect(port?.state?.['@state'], 'port state survives the projection').toBeTruthy();
    for (const s of scans) {
      expect(s).toHaveProperty('status');
      expect(s).toHaveProperty('_id');
    }
  });

  // The size test above reads its port counts from the same projected endpoint
  // it is checking, so a field the projection drops makes both sides agree at
  // zero and the test passes. This one needs an independent source of truth.
  //
  // /scans/:id is that source, but not because it returns the stored document -
  // it does not. FetchOneScan shapes the result through parser.GetHosts and
  // parser.GetVulnerabilities in Go, while the scans table derives the same
  // numbers in JavaScript from the raw structure the list serves. Two separate
  // implementations reading the same stored scan: if the list projection drops a
  // field the table needs, the JS side changes and the Go side does not, and
  // they stop agreeing here.
  test('the list and the detail endpoint agree on every scan', async () => {
    test.setTimeout(180_000); // /scans/:id takes ~13 s for the heaviest scan

    const listRes = await page.request.get(`${PENTEST_API}/scans`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    expect(listRes.status()).toBe(200);
    const list = await listRes.json();
    expect(list.length).toBeGreaterThan(0);

    // What the scans table computes from a list document (Scans.js getOpenPorts
    // and getVulnerabilityCounts).
    const portsFromList = (scan) =>
      [].concat(scan.ndata?.nmap?.host ?? []).filter(Boolean).flatMap((h) =>
        [].concat(h.ports?.port ?? [])
          .filter((p) => (p?.state?.['@state'] || p?.state?.state) === 'open')
          .map((p) => `${p['@portid'] || p.portid}/${p.service?.['@name'] || p.service?.name || 'unknown'}`));

    const risksFromList = (scan) =>
      [].concat(scan.zdata?.site ?? []).filter(Boolean)
        .flatMap((site) => site.alerts || [])
        .map((a) => (a.riskdesc || '').toLowerCase().split(' ')[0])
        .filter(Boolean);

    // The same two quantities as the Go parser reports them.
    const portsFromDetail = (d) =>
      [].concat(d.hosts ?? []).filter(Boolean).flatMap((h) =>
        [].concat(h.ports ?? [])
          .filter((p) => p['@state'] === 'open')
          .map((p) => `${p['@portid']}/${p['@service'] || 'unknown'}`));

    const risksFromDetail = (d) =>
      [].concat(d.zdata ?? []).filter(Boolean)
        .map((a) => (a['@riskdesc'] || '').toLowerCase().split(' ')[0])
        .filter(Boolean);

    const tally = (xs) => xs.slice().sort().join(',');

    // A scan that is still running changes underneath the comparison: an earlier
    // test in this file launches one, so between the list fetch and the detail
    // fetch its status moves created -> running -> finished and its ports appear.
    // Only a scan in a terminal state has values that both endpoints can agree
    // on, so the rest are left out rather than compared and reported as drift.
    const settled = list.filter((s) => s.status === 'finished' || s.status === 'failed');
    expect(settled.length, 'at least one settled scan to compare').toBeGreaterThan(0);

    const divergences = [];
    for (const summary of settled) {
      const detailRes = await page.request.get(`${PENTEST_API}/scans/${summary._id}`, {
        headers: { Authorization: `Bearer ${token}` },
        timeout: 60_000,
      });
      if (detailRes.status() !== 200) {
        divergences.push(`${summary.scan_name}: /scans/:id returned ${detailRes.status()}`);
        continue;
      }
      const detail = await detailRes.json();
      const label = summary.scan_name || summary.name || summary._id;

      for (const [what, fromList, fromDetail] of [
        ['status', summary.status ?? null, detail.status ?? null],
        ['target', summary.target ?? null, detail.target ?? null],
        ['open ports', tally(portsFromList(summary)), tally(portsFromDetail(detail))],
        ['risk levels', tally(risksFromList(summary)), tally(risksFromDetail(detail))],
      ]) {
        if (fromList !== fromDetail) {
          divergences.push(
            `${label} ${what}: list gives ${JSON.stringify(fromList)}, ` +
            `detail gives ${JSON.stringify(fromDetail)}`);
        }
      }
    }
    expect(divergences, divergences.join('\n')).toEqual([]);
  });

  // The wizard's last step is titled "Review & Launch" and its button says
  // "Launch Scan", but the handler only POSTed /scan/create. That inserts a
  // document with status "created" and returns; nothing starts the run. Every
  // scan ever created through the wizard on the validation host - five of them -
  // sat at "created" until somebody pressed Play in the scans table. The old
  // wizard test asserted the HTTP 200 and stopped, so it never saw this.
  //
  // These two poll /scans/:id rather than /scans: the list endpoint ships every
  // scan's whole nmap document (4.5 MB here) and re-downloading that once a
  // second is what makes a poll against it unusable over a slow link.
  test('the create response carries the id of the scan it created', async () => {
    launchedScanName = `wizard-launch-${Date.now()}`;
    await openWizardAndLaunch(page, launchedScanName);
    expect(launchedScanId, 'POST /scan/create must return the new scan id').toBeTruthy();
  });

  test('a scan created through the wizard actually starts', async () => {
    test.skip(!launchedScanId, 'no scan id was returned by /scan/create');
    await expect
      .poll(async () => {
        const res = await page.request.get(`${PENTEST_API}/scans/${launchedScanId}`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (!res.ok()) return `http ${res.status()}`;
        return (await res.json())?.status ?? 'absent';
      }, { timeout: 90000, intervals: [2000] })
      .not.toBe('created');
  });

  test('the SIEM page shows the alerts the manager holds', async () => {
    const gte = new Date(Date.now() - 24 * 3600 * 1000).toISOString().replace(/\.\d+Z$/, 'Z');
    const lte = new Date().toISOString().replace(/\.\d+Z$/, 'Z');
    const res = await page.request.post(`${new URL(page.url()).origin}/api/seuxdr?endpoint=${encodeURIComponent('view/alerts')}`, {
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      data: { query: { org_id: '1', group_id: '', gte, lte } },
    });
    expect(res.status()).toBe(200);
    const body = await res.json();
    const apiAlerts = body.data || [];
    expect(apiAlerts.length, 'manager returns alerts').toBeGreaterThan(0);

    await page.goto('/defsec/siem');
    await page.waitForLoadState('networkidle');
    // The landing tab is the summary; the alert table lives behind "Alerts".
    await expect(page.getByText('SEUXDR Manager is running')).toBeVisible({ timeout: 30000 });
    await expect(page.getByText('Active Agents')).toBeVisible();
    await page.getByRole('button', { name: 'Alerts', exact: true }).click();
    await expect(page.getByText('Security Alerts')).toBeVisible({ timeout: 30000 });

    // The table paginates, so assert on a rule description the API actually
    // returned rather than on a count.
    const descriptions = [...new Set(apiAlerts.map((a) => a?._source?.rule?.description).filter(Boolean))];
    expect(descriptions.length).toBeGreaterThan(0);
    const rendered = await page.locator('body').innerText();
    const shown = descriptions.filter((d) => rendered.includes(d));
    await page.screenshot({ path: `${SHOTS}/siem.png`, fullPage: true });
    expect(shown.length, `none of ${descriptions.length} API rule descriptions appear on the page`).toBeGreaterThan(0);
  });

  test('the SIEM agents tab lists the registered agent', async () => {
    await page.goto('/defsec/siem');
    await page.waitForLoadState('networkidle');
    await page.getByRole('button', { name: 'Agents', exact: true }).click();
    await expect(page.getByText('Ubuntu-Desktop').first()).toBeVisible({ timeout: 30000 });
    await page.screenshot({ path: `${SHOTS}/agents.png`, fullPage: true });
  });

  test('the scan detail shows the vulnerabilities the API reports', async () => {
    const res = await page.request.get(`${PENTEST_API}/scans`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    const scans = await res.json();
    const vulnerScans = scans.filter(
      (s) => s.status === 'finished' && s.network_scan_type === 'vulners' && /^172\.21\.0\.4_/.test(s.name || '')
    );
    expect(vulnerScans.length, 'a finished vulners scan exists').toBeGreaterThan(0);
    const scan = vulnerScans[vulnerScans.length - 1];

    const detail = await (
      await page.request.get(`${PENTEST_API}/scans/${scan._id}`, {
        headers: { Authorization: `Bearer ${token}` },
      })
    ).json();
    const detailPorts = detail.ndata || [];
    const allVulns = detailPorts.flatMap((p) => p.vulnerabilities || []);
    expect(allVulns.length, 'the vulners script produced findings').toBeGreaterThan(0);
    const apiCVEs = allVulns.filter((v) => v.id?.startsWith('CVE-')).length;
    const apiExploits = allVulns.filter((v) => v.is_exploit).length;

    await page.goto('/offsec/pentest/scans');
    await page.waitForLoadState('networkidle');
    await page.locator('select').first().selectOption('50');
    const label = scan.scan_name || scan.name;
    const row = page.locator('tr', { hasText: label }).first();
    await row.locator('button[title="View Details"]').click();

    // The Eye button opens HostDetails, which renders NmapResults.
    const panel = page.locator('div.fixed.inset-0').filter({ hasText: 'Network Scan' }).first();
    await expect(panel.getByText('Open Ports').first()).toBeVisible({ timeout: 30000 });

    // Every headline number must be the API's, not a recount that drifts.
    const summary = (await panel.innerText()).replace(/\s+/g, ' ');
    const mismatches = [];
    const expectNumberNear = (heading, value) => {
      const re = new RegExp(`${heading}\\s*${value}\\b`);
      if (!re.test(summary)) mismatches.push(`${heading} should read ${value} (panel: ${summary.slice(0, 400)})`);
    };
    expectNumberNear('Open Ports', detailPorts.length);
    expectNumberNear('Vulnerabilities', allVulns.length);
    expectNumberNear('CVEs', apiCVEs);
    expectNumberNear('Exploits', apiExploits);
    expect(mismatches, mismatches.join('\n')).toEqual([]);

    // Expand the first port that carries findings and confirm the identifiers
    // behind the count are rendered, not just the count.
    const richest = [...detailPorts]
      .filter((p) => (p.vulnerabilities || []).length)
      .sort((a, b) => b.vulnerabilities.length - a.vulnerabilities.length)[0];
    const portRow = panel
      .locator('tr')
      .filter({ hasText: richest['@portid'] })
      .filter({ hasText: richest['@service'] || '' })
      .first();
    await portRow.click();
    await expect(panel.getByText(`Vulnerabilities for Port ${richest['@portid']}`)).toBeVisible({ timeout: 15000 });
    const body = await panel.innerText();
    const ids = richest.vulnerabilities.map((v) => v.id).filter(Boolean);
    const shown = ids.filter((id) => body.includes(id));
    await page.screenshot({ path: `${SHOTS}/scan-detail-vulners.png`, fullPage: true });
    expect(shown.length, `none of ${ids.length} vulnerability ids are rendered`).toBeGreaterThan(0);
  });

  test('the scan detail shows the web alerts for a web scan', async () => {
    const res = await page.request.get(`${PENTEST_API}/scans`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    const scans = await res.json();
    const webScans = scans.filter((s) => s.status === 'finished' && s.type === 'web');
    expect(webScans.length, 'a finished web scan exists').toBeGreaterThan(0);

    let scan = null;
    let alerts = [];
    for (const candidate of webScans.slice(-6).reverse()) {
      const detail = await (
        await page.request.get(`${PENTEST_API}/scans/${candidate._id}`, {
          headers: { Authorization: `Bearer ${token}` },
        })
      ).json();
      if ((detail.zdata || []).length) {
        scan = candidate;
        alerts = detail.zdata;
        break;
      }
    }
    expect(scan, 'a web scan with alerts exists').not.toBeNull();

    await page.goto('/offsec/pentest/scans');
    await page.waitForLoadState('networkidle');
    await page.locator('select').first().selectOption('50');
    const label = scan.scan_name || scan.name;
    const row = page.locator('tr', { hasText: label }).first();
    await row.locator('button[title="View Details"]').click();

    // A web scan opens on its own tab; the alerts must be there without a click.
    const panel = page.locator('div.fixed.inset-0').filter({ hasText: 'Web Application Scan' }).first();
    await expect(panel.getByText('High Risk').first()).toBeVisible({ timeout: 30000 });
    const body = await panel.innerText();
    const names = [...new Set(alerts.map((a) => a['@name']).filter(Boolean))];
    const shown = names.filter((n) => body.includes(n));
    await page.screenshot({ path: `${SHOTS}/scan-detail-web.png`, fullPage: true });
    expect(shown.length, `none of ${names.length} ZAP alert names are rendered`).toBeGreaterThan(0);
  });
});
