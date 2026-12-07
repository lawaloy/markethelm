import React, { useEffect, useState } from 'react';
import axios from 'axios';
import { Link } from 'react-router';
import { CheckCircleIcon, XMarkIcon } from '@heroicons/react/24/outline';
import { onboardingApi } from '../../services/api';
import type { DataSourceCheck, OnboardingStatus, OnboardingStepName } from '../../types';

interface Props {
  status: OnboardingStatus;
  onStatusChange: (status: OnboardingStatus) => void;
  onReload: () => Promise<void> | void;
}

const STEPS: Array<{ name: OnboardingStepName; title: string }> = [
  { name: 'data_source', title: 'Connect market data' },
  { name: 'first_collection', title: 'Collect your first data' },
  { name: 'first_watch', title: 'Create your first watch' },
];

const inputClass =
  'w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-teal-500 focus:outline-none focus:ring-2 focus:ring-teal-500/30 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100';
const buttonClass =
  'inline-flex items-center justify-center rounded-lg bg-teal-700 px-4 py-2 text-sm font-bold text-white hover:bg-teal-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-500 disabled:cursor-not-allowed disabled:opacity-60';
const secondaryButtonClass =
  'inline-flex items-center justify-center rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-500 disabled:opacity-60 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800';

/** Human copy for refresh failure codes from /api/refresh/status. */
export function collectionErrorMessage(code: string | null | undefined): string | null {
  switch (code) {
    case 'missing_api_key':
      return 'No Finnhub API key is configured. Finish step 1 first.';
    case 'timeout':
      return 'The collection took too long and was stopped. Try again; a slow connection or rate limit can cause this.';
    case 'cancelled':
      return 'The collection was cancelled.';
    case 'collection_failed':
      return 'The collection failed. Check that your API key works (step 1) and see the MarketHelm log files for details.';
    case 'start_failed':
      return 'The collection could not start. Check the server logs and try again.';
    default:
      return null;
  }
}

function apiDetail(err: unknown, fallback: string): string {
  if (axios.isAxiosError(err)) {
    const detail = (err.response?.data as { detail?: unknown } | undefined)?.detail;
    if (typeof detail === 'string') return detail;
  }
  return fallback;
}

function elapsedSeconds(startedAt: string | null | undefined, now: number): number | null {
  if (!startedAt) return null;
  const started = Date.parse(startedAt);
  if (!Number.isFinite(started)) return null;
  return Math.max(0, Math.round((now - started) / 1000));
}

function DataSourceStep({
  status,
  onReload,
}: {
  status: OnboardingStatus;
  onReload: Props['onReload'];
}) {
  const step = status.steps.data_source;
  const keyWorks = step.key_configured && !step.key_rejected;
  const [apiKey, setApiKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [check, setCheck] = useState<DataSourceCheck | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = async (action: () => Promise<{ data: DataSourceCheck }>) => {
    setBusy(true);
    setError(null);
    try {
      const { data } = await action();
      setCheck(data);
      setApiKey('');
      await onReload();
    } catch (err) {
      setError(apiDetail(err, 'The check could not be completed. Try again.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <p>
        MarketHelm reads prices from Finnhub. A free personal key works for self-hosted use; see{' '}
        <a
          href="https://finnhub.io/register"
          target="_blank"
          rel="noopener noreferrer"
          className="font-semibold text-teal-700 hover:underline dark:text-teal-300"
        >
          finnhub.io/register
        </a>
        .
      </p>
      {step.key_rejected && (
        <p className="font-semibold text-red-700 dark:text-red-300">
          Finnhub rejected the saved key. Enter a new one.
        </p>
      )}
      {keyWorks ? (
        <p className="font-semibold text-emerald-700 dark:text-emerald-300">
          A Finnhub key is configured.
        </p>
      ) : step.can_configure ? (
        <form
          className="flex flex-col gap-2 sm:flex-row"
          onSubmit={(event) => {
            event.preventDefault();
            if (apiKey.trim()) void run(() => onboardingApi.saveDataSource(apiKey.trim()));
          }}
        >
          <label htmlFor="onboarding-api-key" className="sr-only">
            Finnhub API key
          </label>
          <input
            id="onboarding-api-key"
            type="password"
            autoComplete="off"
            placeholder="Finnhub API key"
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
            className={inputClass}
          />
          <button type="submit" className={buttonClass} disabled={busy || !apiKey.trim()}>
            {busy ? 'Checking…' : 'Save and check'}
          </button>
        </form>
      ) : (
        <p>
          This server's operator manages the market data key. Ask them to set{' '}
          <code>FINNHUB_API_KEY</code> on the server.
        </p>
      )}
      {step.can_configure && !keyWorks && (
        <p className="text-xs text-slate-500 dark:text-slate-400">
          The key is saved to <code>~/.markethelm/.env</code> on this computer.
        </p>
      )}
      {keyWorks && (
        <button
          type="button"
          className={secondaryButtonClass}
          disabled={busy}
          onClick={() => void run(() => onboardingApi.verifyDataSource())}
        >
          {busy ? 'Checking…' : 'Check connection'}
        </button>
      )}
      {check && (
        <p
          role="status"
          className={
            check.ok ? 'text-emerald-700 dark:text-emerald-300' : 'text-red-700 dark:text-red-300'
          }
        >
          {check.message}
        </p>
      )}
      {error && (
        <p role="alert" className="text-red-700 dark:text-red-300">
          {error}
        </p>
      )}
    </div>
  );
}

function CollectionStep({
  status,
  onReload,
}: {
  status: OnboardingStatus;
  onReload: Props['onReload'];
}) {
  const step = status.steps.first_collection;
  const refresh = step.refresh ?? {};
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!refresh.is_running) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [refresh.is_running]);

  const keyConfigured = status.steps.data_source.key_configured;
  // A "missing key" failure from before the key was saved is stale.
  const failure =
    !refresh.is_running && refresh.last_status !== 'success'
      ? collectionErrorMessage(
          refresh.error_code === 'missing_api_key' && keyConfigured ? null : refresh.error_code,
        )
      : null;
  const elapsed = elapsedSeconds(refresh.started_at, now);

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const { data } = await onboardingApi.startCollection();
      if (data.status === 'error') setError(data.message);
      await onReload();
    } catch (err) {
      setError(apiDetail(err, 'The collection could not start. Try again.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <p>
        The first collection fetches today's quotes for the tracked stocks and builds projections.
        It usually takes a few minutes on a free key.
      </p>
      {refresh.is_running ? (
        <div role="status" aria-live="polite" className="space-y-2">
          <div className="h-2 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-700">
            <div className="h-full w-1/3 animate-pulse rounded-full bg-teal-500" />
          </div>
          <p>
            {refresh.progress || 'Collecting market data…'}
            {elapsed !== null && ` (${elapsed}s elapsed)`}
          </p>
        </div>
      ) : (
        <button
          type="button"
          className={buttonClass}
          disabled={busy || !keyConfigured}
          onClick={() => void start()}
        >
          {busy ? 'Starting…' : failure ? 'Try again' : 'Collect market data'}
        </button>
      )}
      {!keyConfigured && !refresh.is_running && (
        <p className="text-xs text-slate-500 dark:text-slate-400">Connect a data source first.</p>
      )}
      {(error || failure) && (
        <p role="alert" className="text-red-700 dark:text-red-300">
          {error || failure}
        </p>
      )}
    </div>
  );
}

function WatchStep({ onStatusChange }: { onStatusChange: Props['onStatusChange'] }) {
  const [symbol, setSymbol] = useState('');
  const [operator, setOperator] = useState<'less_than' | 'greater_than'>('less_than');
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const price = Number(value);
    if (!symbol.trim() || !Number.isFinite(price) || price <= 0) {
      setError('Enter a symbol and a price greater than zero.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const { data } = await onboardingApi.createFirstWatch({
        symbol: symbol.trim(),
        operator,
        value: price,
      });
      onStatusChange(data.status);
    } catch (err) {
      setError(apiDetail(err, 'The watch could not be saved. Try again.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <p>
        A watch alerts you when a price crosses a level. You can add email or webhook delivery later
        in{' '}
        <Link
          to="/alerts"
          className="font-semibold text-teal-700 hover:underline dark:text-teal-300"
        >
          Helmtower
        </Link>
        .
      </p>
      <form
        className="grid gap-2 sm:grid-cols-[1fr_auto_1fr_auto]"
        onSubmit={(event) => void submit(event)}
      >
        <label className="sr-only" htmlFor="onboarding-symbol">
          Symbol
        </label>
        <input
          id="onboarding-symbol"
          placeholder="Symbol, e.g. AAPL"
          value={symbol}
          maxLength={16}
          onChange={(event) => setSymbol(event.target.value.toUpperCase())}
          className={inputClass}
        />
        <label className="sr-only" htmlFor="onboarding-operator">
          Condition
        </label>
        <select
          id="onboarding-operator"
          value={operator}
          onChange={(event) => setOperator(event.target.value as 'less_than' | 'greater_than')}
          className={inputClass}
        >
          <option value="less_than">falls below</option>
          <option value="greater_than">rises above</option>
        </select>
        <label className="sr-only" htmlFor="onboarding-price">
          Price
        </label>
        <input
          id="onboarding-price"
          type="number"
          inputMode="decimal"
          min="0"
          step="any"
          placeholder="Price"
          value={value}
          onChange={(event) => setValue(event.target.value)}
          className={inputClass}
        />
        <button type="submit" className={buttonClass} disabled={busy}>
          {busy ? 'Saving…' : 'Create watch'}
        </button>
      </form>
      {error && (
        <p role="alert" className="text-red-700 dark:text-red-300">
          {error}
        </p>
      )}
    </div>
  );
}

/** Guided first-run flow: data source → first collection → first watch. */
const OnboardingGuide: React.FC<Props> = ({ status, onStatusChange, onReload }) => {
  const [dismissing, setDismissing] = useState(false);
  const current = status.current_step;

  const dismiss = async () => {
    setDismissing(true);
    try {
      const { data } = await onboardingApi.setDismissed(true);
      onStatusChange(data);
    } catch {
      setDismissing(false);
    }
  };

  return (
    <section
      aria-labelledby="onboarding-title"
      className="mt-5 rounded-xl border border-teal-500/40 bg-[#f3f6f9] p-5 text-sm text-slate-700 sm:p-6 dark:bg-[#0e1b2a] dark:text-slate-300"
    >
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2
            id="onboarding-title"
            className="text-lg font-extrabold text-slate-950 dark:text-white"
          >
            Get MarketHelm ready
          </h2>
          <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
            Three steps to your first market snapshot and alert.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void dismiss()}
          disabled={dismissing}
          className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-semibold text-slate-600 hover:bg-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-500 dark:text-slate-400 dark:hover:bg-slate-800"
        >
          <XMarkIcon className="h-4 w-4" aria-hidden="true" />
          Skip setup
        </button>
      </div>
      <ol className="mt-5 space-y-3">
        {STEPS.map(({ name, title }, index) => {
          const done = status.steps[name].done;
          const active = current === name;
          return (
            <li
              key={name}
              aria-current={active ? 'step' : undefined}
              className={`rounded-lg border p-4 ${
                active
                  ? 'border-teal-500 bg-white dark:bg-[#122235]'
                  : 'border-slate-200 dark:border-[#26384d]'
              }`}
            >
              <div className="flex items-center gap-3">
                {done ? (
                  <>
                    <CheckCircleIcon className="h-6 w-6 text-emerald-500" aria-hidden="true" />
                    <span className="sr-only">Done:</span>
                  </>
                ) : (
                  <span className="flex h-6 w-6 items-center justify-center rounded-full border border-slate-400 text-xs font-bold">
                    {index + 1}
                  </span>
                )}
                <h3 className="font-bold text-slate-900 dark:text-slate-100">{title}</h3>
              </div>
              {active && (
                <div className="mt-3 pl-9">
                  {name === 'data_source' && <DataSourceStep status={status} onReload={onReload} />}
                  {name === 'first_collection' && (
                    <CollectionStep status={status} onReload={onReload} />
                  )}
                  {name === 'first_watch' && <WatchStep onStatusChange={onStatusChange} />}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
};

export default OnboardingGuide;
