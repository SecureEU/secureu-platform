import { test } from '@playwright/test';
import fs from 'fs';
import path from 'path';

// Reads back what the charts actually render, so the numbers on screen can be
// compared against the API that fed them. Recharts draws its labels as <text>
// inside the SVG, so the tick labels and the legend are readable from the DOM
// without any instrumentation in the app.
//
// Several dashboards open on a tab that has no charts on it (SSL opens on
// "scanner", Red Flags on "logs"), so a page is visited once per tab that
// holds a chart; `tab` is the visible text of the control that switches to it.
//
//   PLAYWRIGHT_BASE_URL=http://172.16.204.234:3000 \
//   npx playwright test tests/chart-audit.spec.js

const EMAIL = process.env.TOUR_EMAIL || 'admin@secur-eu.test';
const PASSWORD = process.env.TOUR_PASSWORD || 'SecurEU-Admin-2026!';
const OUT = path.resolve('printscreens/charts');

const PAGES = [
  ['/', 'home', null],
  ['/offsec/pentest/dashboard', 'pentest-dashboard', null],
  ['/cti/vsp', 'vsp', null],
  ['/cti/redflags', 'redflags-analytics', 'Analytics'],
  ['/defsec/siem', 'siem', null],
  ['/defsec/sqs', 'sqs', null],
  ['/defsec/dtmad', 'dtmad', null],
  ['/offsec/ssl', 'ssl-analytics', 'Analytics'],
  ['/offsec/ssl', 'ssl-hosts', 'Hosts'],
];

test.describe('Chart audit', () => {
  test.describe.configure({ mode: 'serial' });
  test.setTimeout(120000);

  let context, page;
  const out = {};

  test.beforeAll(async ({ browser }) => {
    fs.mkdirSync(OUT, { recursive: true });
    context = await browser.newContext({ ignoreHTTPSErrors: true });
    page = await context.newPage();
    await page.goto('/login');
    await page.fill('#email', EMAIL);
    await page.fill('#password', PASSWORD);
    await Promise.all([
      page.waitForResponse((r) => r.url().includes('/api/v1/auth/login')),
      page.click('button[type="submit"]'),
    ]);
    await page.waitForFunction(() => !!window.localStorage.getItem('accessToken'), null, {
      timeout: 15000,
    });
  });

  test.afterAll(async () => {
    fs.writeFileSync(path.join(OUT, 'charts.json'), JSON.stringify(out, null, 2));
    await context?.close();
  });

  for (const [route, name, tab] of PAGES) {
    test(`charts on ${name}`, async () => {
      await page.goto(route, { waitUntil: 'domcontentloaded' });
      await page.waitForLoadState('networkidle', { timeout: 40000 }).catch(() => {});

      if (tab) {
        const control = page
          .locator(`button:has-text("${tab}"), [role="tab"]:has-text("${tab}"), a:has-text("${tab}")`)
          .first();
        if (await control.count()) {
          await control.click().catch(() => {});
          await page.waitForLoadState('networkidle', { timeout: 25000 }).catch(() => {});
        }
      }
      // Recharts mounts its SVG after the data resolves.
      await page.waitForTimeout(4000);

      out[name] = await page.evaluate(() => {
        const charts = [...document.querySelectorAll('svg.recharts-surface')].map((svg, i) => {
          const texts = [...svg.querySelectorAll('text')]
            .map((t) => (t.textContent || '').trim())
            .filter(Boolean);
          let el = svg.closest('div');
          let title = '';
          for (let hop = 0; hop < 6 && el; hop++) {
            const h = el.querySelector('h1,h2,h3,h4,.font-semibold,.font-bold');
            if (h && h.textContent.trim()) {
              title = h.textContent.trim().slice(0, 70);
              break;
            }
            el = el.parentElement;
          }
          return { index: i, title, labels: texts.slice(0, 40) };
        });
        return { url: location.pathname, charts };
      });

      await page.screenshot({ path: `${OUT}/${name}.png`, fullPage: true });
    });
  }
});
