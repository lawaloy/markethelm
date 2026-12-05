import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import Dashboard from './Dashboard';
import type { OnboardingStatus } from '../types';

const apiMocks = vi.hoisted(() => ({
  getOverview: vi.fn(),
  getMovers: vi.fn(),
  get: vi.fn(),
  setDismissed: vi.fn(),
}));

vi.mock('../services/api', () => ({
  marketApi: { getOverview: apiMocks.getOverview, getMovers: apiMocks.getMovers },
  onboardingApi: { get: apiMocks.get, setDismissed: apiMocks.setDismissed },
}));
vi.mock('./Summary', () => ({ default: () => <section>Market brief</section> }));
vi.mock('../components/common/ExportButton', () => ({ default: () => null }));

const notFound = { isAxiosError: true, response: { status: 404, data: {} }, message: 'nf' };

function onboarding(show: boolean, dismissed = false): OnboardingStatus {
  return {
    mode: 'local',
    show,
    dismissed,
    completed: false,
    current_step: 'data_source',
    steps: {
      data_source: {
        done: false,
        provider: 'finnhub',
        key_configured: false,
        key_rejected: false,
        can_configure: true,
      },
      first_collection: { done: false, latest_date: null, needs_fetch: true, refresh: {} },
      first_watch: { done: false, active_watches: 0 },
    },
  };
}

function renderDashboard() {
  render(
    <MemoryRouter>
      <Dashboard />
    </MemoryRouter>,
  );
}

describe('Dashboard first-run onboarding', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('shows the guided flow instead of an empty screen when there is no data', async () => {
    apiMocks.getOverview.mockRejectedValue(notFound);
    apiMocks.get.mockResolvedValue({ data: onboarding(true) });
    renderDashboard();

    expect(await screen.findByRole('heading', { name: 'Get MarketHelm ready' })).toBeTruthy();
    expect(screen.queryByText(/No data yet/)).toBeNull();
  });

  it('keeps a load error visible once data has been collected', async () => {
    const serverError = { isAxiosError: true, response: { status: 500, data: {} }, message: 'x' };
    const status = onboarding(true);
    status.current_step = 'first_watch';
    status.steps.data_source.done = true;
    status.steps.first_collection = {
      done: true,
      latest_date: '2026-12-04',
      needs_fetch: false,
      refresh: {},
    };
    apiMocks.getOverview.mockRejectedValue(serverError);
    apiMocks.get.mockResolvedValue({ data: status });
    renderDashboard();

    expect(await screen.findByRole('heading', { name: 'Get MarketHelm ready' })).toBeTruthy();
    expect(screen.getByText(/Service is temporarily unavailable/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeTruthy();
  });

  it('falls back to the empty state with a way to reopen after dismissal', async () => {
    apiMocks.getOverview.mockRejectedValue(notFound);
    apiMocks.get.mockResolvedValue({ data: onboarding(false, true) });
    apiMocks.setDismissed.mockResolvedValueOnce({ data: onboarding(true) });
    renderDashboard();

    const reopen = await screen.findByRole('button', { name: 'Show setup guide' });
    expect(screen.getByText(/No data yet/)).toBeTruthy();
    fireEvent.click(reopen);
    await waitFor(() => expect(apiMocks.setDismissed).toHaveBeenCalledWith(false));
    expect(await screen.findByRole('heading', { name: 'Get MarketHelm ready' })).toBeTruthy();
  });
});
