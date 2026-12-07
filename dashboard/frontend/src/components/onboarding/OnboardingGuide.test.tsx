import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import OnboardingGuide, { collectionErrorMessage } from './OnboardingGuide';
import { useOnboarding } from './useOnboarding';
import type { OnboardingStatus } from '../../types';

const apiMocks = vi.hoisted(() => ({
  get: vi.fn(),
  setDismissed: vi.fn(),
  saveDataSource: vi.fn(),
  verifyDataSource: vi.fn(),
  startCollection: vi.fn(),
  createFirstWatch: vi.fn(),
}));

vi.mock('../../services/api', () => ({ onboardingApi: apiMocks }));

function status(overrides: Partial<OnboardingStatus> = {}, steps: Record<string, unknown> = {}) {
  const base: OnboardingStatus = {
    mode: 'local',
    show: true,
    dismissed: false,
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
      first_collection: {
        done: false,
        latest_date: null,
        needs_fetch: true,
        refresh: { is_running: false, last_status: 'idle', error_code: null },
      },
      first_watch: { done: false, active_watches: 0 },
    },
  };
  return { ...base, ...overrides, steps: { ...base.steps, ...steps } } as OnboardingStatus;
}

function renderGuide(value: OnboardingStatus, onReload = vi.fn(), onStatusChange = vi.fn()) {
  render(
    <MemoryRouter>
      <OnboardingGuide status={value} onReload={onReload} onStatusChange={onStatusChange} />
    </MemoryRouter>,
  );
  return { onReload, onStatusChange };
}

describe('OnboardingGuide', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.useRealTimers();
  });

  it('saves a local key, shows the check result, and reloads status', async () => {
    apiMocks.saveDataSource.mockResolvedValueOnce({
      data: { ok: false, code: 'unauthorized', message: 'Finnhub rejected the API key.' },
    });
    const { onReload } = renderGuide(status());

    expect(screen.getByRole('listitem', { current: 'step' }).textContent).toContain(
      'Connect market data',
    );
    fireEvent.change(screen.getByLabelText('Finnhub API key'), { target: { value: ' k1 ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save and check' }));

    expect(await screen.findByText('Finnhub rejected the API key.')).toBeTruthy();
    expect(apiMocks.saveDataSource).toHaveBeenCalledWith('k1');
    expect(onReload).toHaveBeenCalled();
  });

  it('keeps the key form open after Finnhub rejects the saved key', () => {
    renderGuide(
      status(
        {},
        {
          data_source: {
            done: false,
            provider: 'finnhub',
            key_configured: true,
            key_rejected: true,
            can_configure: true,
          },
        },
      ),
    );
    expect(screen.getByText(/Finnhub rejected the saved key/)).toBeTruthy();
    expect(screen.getByLabelText('Finnhub API key')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Check connection' })).toBeNull();
  });

  it('tells hosted users the operator manages the key', () => {
    renderGuide(
      status(
        { mode: 'account' },
        {
          data_source: {
            done: false,
            provider: 'finnhub',
            key_configured: false,
            key_rejected: false,
            can_configure: false,
          },
        },
      ),
    );
    expect(screen.queryByLabelText('Finnhub API key')).toBeNull();
    expect(screen.getByText(/operator manages the market data key/)).toBeTruthy();
  });

  it('starts the first collection and shows progress and errors', async () => {
    apiMocks.startCollection.mockResolvedValueOnce({ data: { status: 'started', message: '' } });
    const keyReady = {
      data_source: {
        done: true,
        provider: 'finnhub',
        key_configured: true,
        key_rejected: false,
        can_configure: true,
      },
    };
    const { onReload } = renderGuide(status({ current_step: 'first_collection' }, keyReady));
    fireEvent.click(screen.getByRole('button', { name: 'Collect market data' }));
    await waitFor(() => expect(onReload).toHaveBeenCalled());
    cleanup();

    renderGuide(
      status(
        { current_step: 'first_collection' },
        {
          ...keyReady,
          first_collection: {
            done: false,
            latest_date: null,
            needs_fetch: true,
            refresh: {
              is_running: true,
              progress: 'Refreshing...',
              started_at: new Date(Date.now() - 5000).toISOString(),
            },
          },
        },
      ),
    );
    expect(screen.getByRole('status').textContent).toMatch(/Refreshing\.\.\. \(\d+s elapsed\)/);
    cleanup();

    renderGuide(
      status(
        { current_step: 'first_collection' },
        {
          ...keyReady,
          first_collection: {
            done: false,
            latest_date: null,
            needs_fetch: true,
            refresh: { is_running: false, last_status: 'error', error_code: 'collection_failed' },
          },
        },
      ),
    );
    expect(screen.getByRole('alert').textContent).toContain('The collection failed');
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy();
  });

  it('hides a stale missing-key error once a key is configured', () => {
    renderGuide(
      status(
        { current_step: 'first_collection' },
        {
          data_source: {
            done: true,
            provider: 'finnhub',
            key_configured: true,
            key_rejected: false,
            can_configure: true,
          },
          first_collection: {
            done: false,
            latest_date: null,
            needs_fetch: true,
            refresh: { is_running: false, last_status: 'error', error_code: 'missing_api_key' },
          },
        },
      ),
    );
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('creates the first watch and passes the new status up', async () => {
    const completed = status({ show: false, completed: true, current_step: null });
    apiMocks.createFirstWatch.mockResolvedValueOnce({ data: { alert: {}, status: completed } });
    const { onStatusChange } = renderGuide(status({ current_step: 'first_watch' }));

    fireEvent.change(screen.getByLabelText('Symbol'), { target: { value: 'aapl' } });
    fireEvent.change(screen.getByLabelText('Condition'), { target: { value: 'greater_than' } });
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '200' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create watch' }));

    await waitFor(() => expect(onStatusChange).toHaveBeenCalledWith(completed));
    expect(apiMocks.createFirstWatch).toHaveBeenCalledWith({
      symbol: 'AAPL',
      operator: 'greater_than',
      value: 200,
    });
  });

  it('validates the watch form before calling the API', async () => {
    renderGuide(status({ current_step: 'first_watch' }));
    fireEvent.click(screen.getByRole('button', { name: 'Create watch' }));
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(apiMocks.createFirstWatch).not.toHaveBeenCalled();
  });

  it('persists dismissal through the API', async () => {
    const dismissed = status({ show: false, dismissed: true });
    apiMocks.setDismissed.mockResolvedValueOnce({ data: dismissed });
    const { onStatusChange } = renderGuide(status());
    fireEvent.click(screen.getByRole('button', { name: 'Skip setup' }));
    await waitFor(() => expect(onStatusChange).toHaveBeenCalledWith(dismissed));
    expect(apiMocks.setDismissed).toHaveBeenCalledWith(true);
  });

  it('maps collection error codes to copy', () => {
    expect(collectionErrorMessage('timeout')).toContain('too long');
    expect(collectionErrorMessage(null)).toBeNull();
  });
});

function HookProbe({ onDataReady }: { onDataReady: () => void }) {
  const { status: value, loaded, reload } = useOnboarding(onDataReady);
  return (
    <>
      <span data-testid="hook">{loaded ? (value?.current_step ?? 'hidden') : 'loading'}</span>
      <button type="button" onClick={() => void reload()}>
        reload
      </button>
    </>
  );
}

describe('useOnboarding', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.useRealTimers();
  });

  it('hides the guide when status cannot load', async () => {
    apiMocks.get.mockRejectedValueOnce(new Error('401'));
    render(<HookProbe onDataReady={vi.fn()} />);
    await waitFor(() => expect(screen.getByTestId('hook').textContent).toBe('hidden'));
  });

  it('polls while collecting and signals when data is ready', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const running = status(
      { current_step: 'first_collection' },
      {
        first_collection: {
          done: false,
          latest_date: null,
          needs_fetch: true,
          refresh: { is_running: true },
        },
      },
    );
    const ready = status(
      { current_step: 'first_watch' },
      {
        first_collection: {
          done: true,
          latest_date: '2026-12-04',
          needs_fetch: false,
          refresh: { is_running: false, last_status: 'success' },
        },
      },
    );
    apiMocks.get.mockResolvedValueOnce({ data: running }).mockResolvedValueOnce({ data: ready });
    const onDataReady = vi.fn();
    render(<HookProbe onDataReady={onDataReady} />);

    await waitFor(() => expect(screen.getByTestId('hook').textContent).toBe('first_collection'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    await waitFor(() => expect(screen.getByTestId('hook').textContent).toBe('first_watch'));
    expect(onDataReady).toHaveBeenCalledTimes(1);
  });

  it('signals data once when a collection finished before any poll saw it running', async () => {
    const idle = status({ current_step: 'first_collection' });
    const ready = status(
      { current_step: 'first_watch' },
      {
        first_collection: {
          done: true,
          latest_date: '2026-12-04',
          needs_fetch: false,
          refresh: { is_running: false, last_status: 'success' },
        },
      },
    );
    apiMocks.get
      .mockResolvedValueOnce({ data: idle })
      .mockResolvedValueOnce({ data: ready })
      .mockResolvedValueOnce({ data: ready });
    const onDataReady = vi.fn();
    render(<HookProbe onDataReady={onDataReady} />);

    await waitFor(() => expect(screen.getByTestId('hook').textContent).toBe('first_collection'));
    fireEvent.click(screen.getByRole('button', { name: 'reload' }));
    await waitFor(() => expect(screen.getByTestId('hook').textContent).toBe('first_watch'));
    fireEvent.click(screen.getByRole('button', { name: 'reload' }));
    await waitFor(() => expect(apiMocks.get).toHaveBeenCalledTimes(3));
    expect(onDataReady).toHaveBeenCalledTimes(1);
  });

  it('does not signal when data already existed on first load', async () => {
    const ready = status(
      { current_step: 'first_watch' },
      {
        first_collection: {
          done: true,
          latest_date: '2026-12-04',
          needs_fetch: false,
          refresh: {},
        },
      },
    );
    apiMocks.get.mockResolvedValue({ data: ready });
    const onDataReady = vi.fn();
    render(<HookProbe onDataReady={onDataReady} />);

    await waitFor(() => expect(screen.getByTestId('hook').textContent).toBe('first_watch'));
    expect(onDataReady).not.toHaveBeenCalled();
  });
});
