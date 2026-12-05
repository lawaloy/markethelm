import type { Page } from '@playwright/test';
import { expect, test } from '../fixtures';

type Step = 'data_source' | 'first_collection' | 'first_watch' | null;

function onboardingStatus(step: Step, overrides: Record<string, unknown> = {}) {
  const keyConfigured = step !== 'data_source';
  const hasData = step === 'first_watch' || step === null;
  return {
    mode: 'local',
    show: step !== null,
    dismissed: false,
    completed: step === null,
    current_step: step,
    steps: {
      data_source: {
        done: keyConfigured,
        provider: 'finnhub',
        key_configured: keyConfigured,
        key_rejected: false,
        can_configure: true,
      },
      first_collection: {
        done: hasData,
        latest_date: hasData ? '2026-12-04' : null,
        needs_fetch: !hasData,
        refresh: { is_running: false, last_status: 'idle', error_code: null },
      },
      first_watch: { done: step === null, active_watches: step === null ? 1 : 0 },
    },
    ...overrides,
  };
}

/** Simulate a fresh install: no saved market data and a guide driven by stubs. */
async function stubFreshInstall(page: Page) {
  let current: Step = 'data_source';
  // Until the first collection there is no data; afterwards the seeded backend answers.
  await page.route('**/api/market/overview', (route) =>
    current === 'data_source' || current === 'first_collection'
      ? route.fulfill({ status: 404, json: { detail: 'No data available.' } })
      : route.fallback(),
  );
  await page.route('**/api/onboarding', (route) =>
    route.fulfill({ status: 200, json: onboardingStatus(current) }),
  );
  await page.route('**/api/onboarding/data-source', (route) => {
    current = 'first_collection';
    return route.fulfill({
      status: 200,
      json: { ok: true, code: 'ok', message: 'Finnhub is reachable and the key works.' },
    });
  });
  await page.route('**/api/refresh', (route) => {
    current = 'first_watch';
    return route.fulfill({
      status: 200,
      json: { status: 'started', message: '', last_refresh: null, is_running: true },
    });
  });
  await page.route('**/api/onboarding/first-watch', (route) => {
    current = null;
    return route.fulfill({ status: 200, json: { alert: {}, status: onboardingStatus(null) } });
  });
}

test.describe('First-run onboarding', () => {
  test('the real API reports local-mode onboarding state', async ({ request }) => {
    const response = await request.get('/api/onboarding');
    expect(response.ok()).toBeTruthy();
    const body = await response.json();
    expect(body.mode).toBe('local');
    expect(Object.keys(body.steps)).toEqual(['data_source', 'first_collection', 'first_watch']);
  });

  test('guides a fresh install from data source to first watch', async ({ page }) => {
    await stubFreshInstall(page);
    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'Get MarketHelm ready' })).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.locator('text=No data yet')).toHaveCount(0);

    await page.getByLabel('Finnhub API key').fill('e2e-key');
    await page.getByRole('button', { name: 'Save and check' }).click();
    // A working key completes step one and moves the guide to the first collection.
    await expect(page.getByRole('button', { name: 'Collect market data' })).toBeVisible();
    await expect(page.getByText('Done:')).toHaveCount(1);

    await page.getByRole('button', { name: 'Collect market data' }).click();
    await expect(page.getByRole('heading', { name: 'Market overview' })).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.getByLabel('Symbol')).toBeVisible();

    await page.getByLabel('Symbol').fill('aapl');
    await page.getByLabel('Price').fill('150');
    await page.getByRole('button', { name: 'Create watch' }).click();
    await expect(page.getByRole('heading', { name: 'Get MarketHelm ready' })).toHaveCount(0);

    await page.screenshot({
      path: test.info().outputPath('onboarding-complete.png'),
      fullPage: true,
    });
  });

  test('legal pages are reachable from the footer', async ({ page }) => {
    await page.goto('/');
    const legal = page.getByRole('navigation', { name: 'Legal' });
    await legal.getByRole('link', { name: 'Terms of Service' }).click();
    await expect(page.getByRole('heading', { name: 'Terms of Service', level: 1 })).toBeVisible();
    await expect(page.getByRole('note')).toContainText('Draft pending legal review');
    await legal.getByRole('link', { name: 'Privacy Policy' }).click();
    await expect(page.getByRole('heading', { name: 'Privacy Policy', level: 1 })).toBeVisible();
  });
});
