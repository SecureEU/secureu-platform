import { test, expect } from '@playwright/test';
import path from 'path';

const SCREENSHOTS = path.resolve('printscreens');

/**
 * VSP dashboard regression tests.
 *
 * The headline case: when POST /predict is unreachable the dashboard used to
 * silently run the local CVSS calculator over its own default metrics
 * (AV:NETWORK/AC:LOW/PR:NONE/UI:NONE/S:UNCHANGED/C:HIGH/I:HIGH/A:HIGH = exactly
 * 9.8 CRITICAL) and render the result as if the model had produced it. A failed
 * prediction must never look like a prediction.
 *
 * Auth note: ProtectedRoute/useAuth decide purely from localStorage
 * (`accessToken` + `user`), so seeding those is enough to render the page and
 * the tests need neither MongoDB nor the auth API.
 */

const PREDICTION_RESULTS = 'h2:has-text("Prediction Results")';

async function openVsp(page, { history = [] } = {}) {
  await page.addInitScript(() => {
    localStorage.setItem('accessToken', 'test-token');
    localStorage.setItem(
      'user',
      JSON.stringify({ id: 'test', email: 'test@example.com', name: 'Test', role: 'admin' })
    );
  });
  // History lives on the pentest API, which is not under test here.
  await page.route('**/vsp/predictions', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(history) })
  );
  await page.goto('/cti/vsp');
  await expect(page.locator('h1:has-text("CVE Vulnerability Score Prediction")')).toBeVisible();
}

async function predict(page, description = 'Remote code execution in the request parser.') {
  await page.locator('textarea').fill(description);
  await page.getByRole('button', { name: 'Predict', exact: true }).click();
}

const MODEL_RESPONSE = {
  input_description: 'x',
  predicted_vector: {
    AV: 'ADJACENT_NETWORK', AC: 'HIGH', PR: 'LOW', UI: 'REQUIRED',
    S: 'UNCHANGED', C: 'LOW', I: 'LOW', A: 'NONE',
  },
  exploitability_score: 1.3,
  impact_score: 2.5,
  cvss_score: 4.2,
  base_severity: 'MEDIUM',
  cvss_vector: 'CVSS:3.1/AV:A/AC:H/PR:L/UI:R/S:U/C:L/I:L/A:N',
};

test.describe('VSP dashboard', () => {
  test('1. unreachable /predict shows an error and never fabricates 9.8 CRITICAL', async ({ page }) => {
    await openVsp(page);
    await page.route('**/predict', (route) => route.abort('connectionrefused'));

    await predict(page);

    // Positive assertions first: a negative-only check passes vacuously.
    await expect(page.getByTestId('vsp-error')).toBeVisible();
    await expect(page.locator(PREDICTION_RESULTS)).toHaveCount(0);
    await expect(page.getByText(/9\.8\s*-\s*CRITICAL/)).toHaveCount(0);
    await expect(page.getByText('CRITICAL')).toHaveCount(0);

    await page.screenshot({ path: `${SCREENSHOTS}/vsp--predict-unreachable.png`, fullPage: true });
  });

  test('2. malformed 200 response is an error, not a score', async ({ page }) => {
    await openVsp(page);
    // No predicted_vector: this used to raise a TypeError on pv.AV, which the
    // same catch swallowed into the 9.8 CRITICAL fallback.
    await page.route('**/predict', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: '{}' })
    );

    await predict(page);

    await expect(page.getByTestId('vsp-error')).toBeVisible();
    await expect(page.locator(PREDICTION_RESULTS)).toHaveCount(0);
    await expect(page.getByText(/9\.8\s*-\s*CRITICAL/)).toHaveCount(0);
  });

  test('3. a successful prediction renders the model output, unlabelled', async ({ page }) => {
    await openVsp(page);
    await page.route('**/predict', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(MODEL_RESPONSE) })
    );

    await predict(page);

    await expect(page.locator(PREDICTION_RESULTS)).toBeVisible();
    await expect(page.getByTestId('vsp-score-badge')).toHaveText(/4\.2\s*-\s*MEDIUM/);
    await expect(page.getByTestId('vsp-local-notice')).toHaveCount(0);
    await expect(page.getByTestId('vsp-error')).toHaveCount(0);
  });

  test('4. a local fallback is labelled as locally computed', async ({ page }) => {
    await openVsp(page);
    await page.route('**/predict', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(MODEL_RESPONSE) })
    );
    await page.route('**/recalculate', (route) => route.abort('connectionrefused'));

    await predict(page);
    await expect(page.locator(PREDICTION_RESULTS)).toBeVisible();

    // Editing a metric with /recalculate down falls back to the local
    // calculator; that is allowed, but it must say so.
    await page.locator('select').first().selectOption('NETWORK');

    await expect(page.getByTestId('vsp-local-notice')).toBeVisible();
    await expect(page.getByTestId('vsp-local-notice')).toContainText(/local/i);
  });

  test('5. ADJACENT_NETWORK is selectable and does not produce NaN - CRITICAL', async ({ page }) => {
    await openVsp(page);
    await page.route('**/predict', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(MODEL_RESPONSE) })
    );
    await page.route('**/recalculate', (route) => route.abort('connectionrefused'));

    await predict(page);
    await expect(page.locator(PREDICTION_RESULTS)).toBeVisible();

    const av = page.locator('select').first();
    await expect(av).toHaveValue('ADJACENT_NETWORK');
    const options = await av.locator('option').allTextContents();
    expect(options).toEqual(['NETWORK', 'ADJACENT_NETWORK', 'LOCAL', 'PHYSICAL']);

    // Re-select it to force a recalculation through the local path.
    await av.selectOption('ADJACENT_NETWORK');
    const badge = page.getByTestId('vsp-score-badge');
    await expect(badge).not.toContainText('NaN');
    const text = (await badge.textContent()).trim();
    const [score, severity] = text.split('-').map((s) => s.trim());
    expect(Number.isFinite(Number(score))).toBe(true);
    // CVSS 3.1 bands: the displayed band must match the displayed score.
    const n = Number(score);
    const expected =
      n === 0 ? 'NONE' : n < 4 ? 'LOW' : n < 7 ? 'MEDIUM' : n < 9 ? 'HIGH' : 'CRITICAL';
    expect(severity).toBe(expected);
  });

  test('6. destructive history buttons are disabled even with history present', async ({ page }) => {
    // With rows in the table the buttons used to be live; "Clear All" sent an
    // unauthenticated DELETE /vsp/predictions that empties the collection.
    await openVsp(page, {
      history: [{
        _id: 'a1', description: 'saved one', vector: 'CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H',
        cvss_score: '9.8', exploitability_score: '3.89', impact_score: '5.87', severity: 'CRITICAL',
      }],
    });
    await expect(page.getByText('saved one')).toBeVisible();

    for (const name of ['Clear All', 'Clear Last']) {
      const button = page.getByRole('button', { name });
      await expect(button).toBeDisabled();
      await expect(button).toHaveAttribute('aria-disabled', 'true');
      await expect(button).toHaveAttribute('title', /disabled/i);
    }
  });
});
