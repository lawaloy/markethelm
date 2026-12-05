import { useCallback, useEffect, useRef, useState } from 'react';
import { onboardingApi } from '../../services/api';
import type { OnboardingStatus } from '../../types';

const POLL_MS = 2000;

/**
 * Loads first-run onboarding state and polls it while a data collection runs.
 * Any failure (signed out in account mode, older server) hides the guide.
 */
export function useOnboarding(onDataReady?: () => void) {
  const [status, setStatus] = useState<OnboardingStatus | null>(null);
  const [loaded, setLoaded] = useState(false);
  const generationRef = useRef(0);
  const dataReadyRef = useRef(onDataReady);
  dataReadyRef.current = onDataReady;

  const reload = useCallback(async () => {
    const generation = ++generationRef.current;
    try {
      const { data } = await onboardingApi.get();
      if (generation !== generationRef.current) return;
      setStatus(data);
    } catch {
      if (generation !== generationRef.current) return;
      setStatus(null);
    } finally {
      if (generation === generationRef.current) setLoaded(true);
    }
  }, []);

  useEffect(() => {
    void reload();
    return () => {
      generationRef.current += 1;
    };
  }, [reload]);

  const running = Boolean(status?.steps.first_collection.refresh?.is_running);
  useEffect(() => {
    if (!running) return undefined;
    const timer = window.setTimeout(() => void reload(), POLL_MS);
    return () => window.clearTimeout(timer);
  }, [running, status, reload]);

  // Reload the dashboard when the first collection lands, even when it finished
  // before a poll ever saw it running.
  const collected = status ? status.steps.first_collection.done : null;
  const collectedRef = useRef<boolean | null>(null);
  useEffect(() => {
    if (collected === null) return;
    if (collectedRef.current === false && collected) dataReadyRef.current?.();
    collectedRef.current = collected;
  }, [collected]);

  return { status, setStatus, reload, loaded };
}
