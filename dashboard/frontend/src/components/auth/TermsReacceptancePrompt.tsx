import React, { useState } from 'react';
import axios from 'axios';
import { Dialog } from '@headlessui/react';
import { Link, useLocation } from 'react-router';
import { useAuth } from '../../contexts/AuthContext';

const LEGAL_PATHS = new Set(['/terms', '/privacy']);

/**
 * Blocks the dashboard for a signed-in hosted user whose recorded terms version is
 * missing or older than the version the server serves, until they accept it again.
 * Local single-user mode has no account, so it never shows.
 */
const TermsReacceptancePrompt: React.FC = () => {
  const { user, multiUserEnabled, acceptTerms, logout } = useAuth();
  const location = useLocation();
  const [checked, setChecked] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Let the user read the documents the prompt links to.
  if (
    !multiUserEnabled ||
    !user?.requires_terms_reacceptance ||
    LEGAL_PATHS.has(location.pathname)
  ) {
    return null;
  }

  const version = user.current_terms_version;

  const handleAccept = async () => {
    setSubmitting(true);
    setError(null);
    try {
      await acceptTerms(version);
    } catch (err) {
      const detail =
        axios.isAxiosError(err) && (err.response?.data as { detail?: string } | undefined)?.detail;
      setError(typeof detail === 'string' ? detail : 'Could not save your acceptance. Try again.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleSignOut = async () => {
    setSubmitting(true);
    setError(null);
    try {
      await logout();
    } catch {
      setError('Sign out failed. Please try again.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog
      open
      onClose={() => {
        // Blocking: only accepting or signing out dismisses the prompt.
      }}
      className="relative z-50"
    >
      <div className="fixed inset-0 bg-slate-950/70 backdrop-blur-sm" aria-hidden="true" />
      <div className="fixed inset-0 overflow-y-auto">
        <div className="flex min-h-full items-center justify-center p-4">
          <Dialog.Panel className="w-full max-w-md rounded-xl border border-slate-300 bg-[#f3f6f9] p-6 text-slate-950 shadow-2xl dark:border-[#31435b] dark:bg-[#0e1b2a] dark:text-slate-100">
            <Dialog.Title className="text-lg font-semibold">
              {user.terms_version ? 'Our terms have been updated' : 'Please review our terms'}
            </Dialog.Title>
            <Dialog.Description className="mt-2 text-sm text-slate-600 dark:text-slate-400">
              Please review and accept the current{' '}
              <Link
                to="/terms"
                className="font-semibold text-teal-700 hover:underline dark:text-teal-300"
              >
                Terms of Service
              </Link>{' '}
              and{' '}
              <Link
                to="/privacy"
                className="font-semibold text-teal-700 hover:underline dark:text-teal-300"
              >
                Privacy Policy
              </Link>
              {version ? (
                <>
                  {' '}
                  (version <span className="font-mono">{version}</span>)
                </>
              ) : null}{' '}
              to keep using MarketHelm.
            </Dialog.Description>

            <label className="mt-4 flex items-start gap-2 text-sm text-slate-700 dark:text-slate-300">
              <input
                type="checkbox"
                checked={checked}
                onChange={(event) => setChecked(event.target.checked)}
                className="mt-1 h-4 w-4 rounded border-slate-300 text-teal-600 focus:ring-teal-500"
              />
              <span>I have read and agree to the updated Terms of Service and Privacy Policy.</span>
            </label>

            {error && (
              <p className="mt-3 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-sm text-red-700 dark:text-red-300">
                {error}
              </p>
            )}

            <div className="mt-6 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <button
                type="button"
                onClick={() => void handleSignOut()}
                disabled={submitting}
                className="rounded-lg px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-200 disabled:opacity-60 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                Sign out
              </button>
              <button
                type="button"
                onClick={() => void handleAccept()}
                disabled={!checked || submitting}
                className="alerts-cta disabled:cursor-not-allowed disabled:opacity-60"
              >
                {submitting ? 'Please wait…' : 'Accept and continue'}
              </button>
            </div>
          </Dialog.Panel>
        </div>
      </div>
    </Dialog>
  );
};

export default TermsReacceptancePrompt;
