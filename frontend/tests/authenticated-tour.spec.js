import { test, expect } from '@playwright/test';
import fs from 'fs';
import path from 'path';

// A logged-in walk through every dashboard route against a real deployment.
//
// The unit and hermetic e2e suites mock the backends, so they cannot catch the
// failure this one is for: the services now validate a bearer token, and a page
// that forgets to send one renders empty with a 401 in the network log and no
// visible error. Driving the real deployment with a real admin token is the
// only way to see that.
//
// Point it at a deployment:
//   PLAYWRIGHT_BASE_URL=http://172.16.204.234:3000 \
//   TOUR_EMAIL=admin@secur-eu.test TOUR_PASSWORD='...' \
//   npx playwright test tests/authenticated-tour.spec.js

const EMAIL = process.env.TOUR_EMAIL || 'admin@secur-eu.test';
const PASSWORD = process.env.TOUR_PASSWORD || 'SecurEU-Admin-2026!';
const SHOTS = path.resolve('printscreens/tour');

// Every route a signed-in operator can reach from the navigation. Docs and
// marketing pages are left out: they render no backend data, so they cannot
// exhibit the 401 this suite is looking for.
const ROUTES = [
  ['/', 'home'],
  ['/hosts', 'hosts'],
  ['/scans', 'scans'],
  ['/exploitation', 'exploitation'],
  ['/offsec/pentest', 'pentest'],
  ['/offsec/pentest/dashboard', 'pentest-dashboard'],
  ['/offsec/pentest/scans', 'pentest-scans'],
  ['/offsec/pentest/assets', 'pentest-assets'],
  ['/offsec/pentest/exploitation', 'pentest-exploitation'],
  ['/offsec/ssl', 'ssl'],
  ['/offsec/darkweb/monitor', 'darkweb'],
  ['/cti', 'cti'],
  ['/cti/vsp', 'vsp'],
  ['/cti/redflags', 'redflags'],
  ['/defsec', 'defsec'],
  ['/defsec/siem', 'siem'],
  ['/defsec/sqs', 'sqs'],
  ['/defsec/dtmad', 'dtmad'],
  ['/profile', 'profile'],
];

// Requests the tour deliberately ignores. A 404 from a route the deployment
// does not serve is a deployment fact, not a regression in the page; the
// auth failures are what this suite asserts on.
const IGNORE_STATUS = new Set([404]);

test.describe('Authenticated tour of a live deployment', () => {
  test.describe.configure({ mode: 'serial' });
  // The dashboards fan out a dozen XHRs on mount, and the config default of
  // 30s is the same as the networkidle wait below - a slow page left no time
  // for the screenshot and failed on that rather than on anything real.
  test.setTimeout(90000);

  // One context for the whole tour: the token lives in localStorage, so a
  // fresh context per route would land on the login page every time.
  let context;
  let page;
  const report = [];

  test.beforeAll(async ({ browser }) => {
    fs.mkdirSync(SHOTS, { recursive: true });
    context = await browser.newContext({ ignoreHTTPSErrors: true });
    page = await context.newPage();
  });

  test.afterAll(async () => {
    fs.writeFileSync(
      path.join(SHOTS, 'report.json'),
      JSON.stringify(report, null, 2)
    );
    await context?.close();
  });

  test('logs in with real credentials', async () => {
    await page.goto('/login');
    await page.waitForLoadState('domcontentloaded');
    await page.fill('#email', EMAIL);
    await page.fill('#password', PASSWORD);
    await Promise.all([
      page.waitForResponse(
        (r) => r.url().includes('/api/v1/auth/login') && r.request().method() === 'POST'
      ),
      page.click('button[type="submit"]'),
    ]);

    // The token is what every later page depends on, so assert on it rather
    // than on a redirect that a layout change could move.
    await expect
      .poll(
        async () => page.evaluate(() => window.localStorage.getItem('accessToken')),
        { timeout: 15000, message: 'login did not store an access token' }
      )
      .toBeTruthy();

    const role = await page.evaluate(() => {
      const t = window.localStorage.getItem('accessToken');
      if (!t) return null;
      try {
        return JSON.parse(atob(t.split('.')[1])).role;
      } catch {
        return null;
      }
    });
    // A non-admin token loads every page but 403s on each action, which would
    // make the rest of the tour read as broken pages rather than as the role
    // model it actually is.
    expect(role, 'tour account must be an admin').toBe('admin');
    await page.screenshot({ path: `${SHOTS}/00-logged-in.png`, fullPage: true });
  });

  for (const [route, name] of ROUTES) {
    test(`loads ${route}`, async () => {
      const failures = [];
      const consoleErrors = [];

      const onResponse = (res) => {
        const status = res.status();
        if (status >= 400 && !IGNORE_STATUS.has(status)) {
          failures.push({ status, url: res.url(), method: res.request().method() });
        }
      };
      const onConsole = (msg) => {
        if (msg.type() === 'error') consoleErrors.push(msg.text().slice(0, 300));
      };
      const onPageError = (err) => consoleErrors.push(`pageerror: ${String(err).slice(0, 300)}`);

      page.on('response', onResponse);
      page.on('console', onConsole);
      page.on('pageerror', onPageError);

      try {
        await page.goto(route, { waitUntil: 'domcontentloaded' });
        // networkidle rather than a fixed sleep: these dashboards fan out a
        // dozen XHRs on mount and the 401s arrive after first paint.
        await page.waitForLoadState('networkidle', { timeout: 30000 }).catch(() => {});
        await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true });
      } finally {
        page.off('response', onResponse);
        page.off('console', onConsole);
        page.off('pageerror', onPageError);
      }

      const authFailures = failures.filter((f) => f.status === 401 || f.status === 403);
      const otherFailures = failures.filter((f) => f.status !== 401 && f.status !== 403);

      report.push({ route, authFailures, otherFailures, consoleErrors });

      // Being bounced to /login means the token was rejected outright.
      expect(page.url(), `${route} redirected to login`).not.toContain('/login');

      // The assertion this suite exists for. A 401 or 403 after a successful
      // admin login is either a page that forgot its token or a route gated
      // against the role the dashboard actually mints.
      expect(
        authFailures,
        `${route} made ${authFailures.length} unauthorised request(s): ` +
          JSON.stringify(authFailures, null, 2)
      ).toEqual([]);
    });
  }
});
