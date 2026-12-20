import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { Link, useNavigate, useSearchParams } from 'react-router';
import { fieldClass } from '../components/alerts/alertsUtils';
import { useAuth } from '../contexts/AuthContext';
import { authApi, legalApi } from '../services/api';
import type { SignUpStatus } from '../types';
import { SIGN_UP_ACKNOWLEDGEMENT } from '../utils/disclaimer';

type AuthMode = 'sign-in' | 'sign-up';

/** Matches backend `MAX_PASSWORD_LENGTH` (markethelm/storage/users.py). */
export const MAX_PASSWORD_LENGTH = 128;

/** Only same-app relative paths; reject protocol-relative and external URLs. */
export function safeReturnPath(raw: string | null): string {
  // Backslashes can be treated as separators in some browsers (open-redirect).
  if (!raw || !raw.startsWith('/') || raw.startsWith('//') || raw.includes('\\')) {
    return '/alerts';
  }
  return raw;
}

const SignIn: React.FC = () => {
  const { login, register, multiUserEnabled, loading } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [mode, setMode] = useState<AuthMode>('sign-in');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [acceptedTerms, setAcceptedTerms] = useState(false);
  const [termsVersion, setTermsVersion] = useState<string | undefined>(undefined);
  const [inviteCode, setInviteCode] = useState('');
  const [signUpStatus, setSignUpStatus] = useState<SignUpStatus | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // Record the exact document version shown; the server rejects a stale one with 409.
  useEffect(() => {
    if (mode !== 'sign-up' || termsVersion) return;
    let active = true;
    legalApi
      .getIndex()
      .then(({ data }) => {
        if (active) setTermsVersion(data.version);
      })
      .catch(() => {
        // The server records its current version when none is sent.
      });
    return () => {
      active = false;
    };
  }, [mode, termsVersion]);

  // Closed-pilot flags decide whether to show the invite code field and pilot notice.
  useEffect(() => {
    if (mode !== 'sign-up' || signUpStatus) return;
    let active = true;
    authApi
      .signUpStatus()
      .then(({ data }) => {
        if (active) setSignUpStatus(data);
      })
      .catch(() => {
        // Unknown status: show the plain form; the server still enforces the gate.
      });
    return () => {
      active = false;
    };
  }, [mode, signUpStatus]);

  const returnTo = safeReturnPath(searchParams.get('return'));

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      if (mode === 'sign-in') {
        await login(email.trim(), password);
      } else {
        if (!acceptedTerms) {
          setError('Accept the Terms of Service and Privacy Policy to create an account.');
          return;
        }
        await register(email.trim(), password, termsVersion, inviteCode.trim() || undefined);
      }
      if (!mountedRef.current) return;
      navigate(returnTo, { replace: true });
    } catch (err) {
      if (!mountedRef.current) return;
      if (
        axios.isAxiosError(err) &&
        (err.response?.status === 409 || err.response?.status === 403)
      ) {
        // The documents changed since this form loaded; fetch the new version.
        setTermsVersion(undefined);
        // A 403 can mean the pilot settings changed; reload the sign-up flags.
        setSignUpStatus(null);
      }
      const detail =
        axios.isAxiosError(err) && (err.response?.data as { detail?: string } | undefined)?.detail;
      setError(typeof detail === 'string' ? detail : 'Authentication failed. Please try again.');
    } finally {
      if (mountedRef.current) {
        setSubmitting(false);
      }
    }
  };

  if (loading) {
    return (
      <div className="alerts-page mx-auto max-w-md px-4 py-16 sm:px-6">
        <div className="h-8 w-40 animate-pulse rounded-lg bg-slate-200 dark:bg-slate-700" />
      </div>
    );
  }

  if (!multiUserEnabled) {
    return (
      <div className="alerts-page mx-auto max-w-md px-4 py-16 sm:px-6">
        <div className="alerts-card p-8 text-center">
          <h1 className="text-xl font-semibold text-slate-900 dark:text-slate-100">
            Sign-in not required
          </h1>
          <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">
            This server runs in single-user mode. Helmtower uses the local alerts config without an
            account.
          </p>
          <Link to="/alerts" className="alerts-cta mt-6 inline-flex">
            Go to Helmtower
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="alerts-page mx-auto max-w-md px-4 py-12 sm:px-6">
      <div className="alerts-card p-8">
        <p className="text-xs font-semibold uppercase tracking-[0.2em] text-teal-600 dark:text-teal-400">
          Helmtower
        </p>
        <h1 className="mt-2 text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">
          {mode === 'sign-in' ? 'Sign in' : 'Create account'}
        </h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
          {mode === 'sign-in'
            ? 'Access your private watches and delivery settings.'
            : 'Register to save watches on this hosted MarketHelm instance.'}
        </p>

        <div className="mt-6 flex rounded-xl bg-slate-100 p-1 dark:bg-slate-800">
          <button
            type="button"
            onClick={() => {
              setMode('sign-in');
              setError(null);
            }}
            className={`flex-1 rounded-lg px-3 py-2 text-sm font-medium transition ${
              mode === 'sign-in'
                ? 'bg-white text-slate-900 shadow-sm dark:bg-slate-700 dark:text-slate-100'
                : 'text-slate-600 dark:text-slate-400'
            }`}
          >
            Sign in
          </button>
          <button
            type="button"
            onClick={() => {
              setMode('sign-up');
              setError(null);
            }}
            className={`flex-1 rounded-lg px-3 py-2 text-sm font-medium transition ${
              mode === 'sign-up'
                ? 'bg-white text-slate-900 shadow-sm dark:bg-slate-700 dark:text-slate-100'
                : 'text-slate-600 dark:text-slate-400'
            }`}
          >
            Sign up
          </button>
        </div>

        <form
          className="mt-6 space-y-4"
          aria-label="Authentication form"
          onSubmit={(event) => void handleSubmit(event)}
        >
          <div>
            <label
              htmlFor="auth-email"
              className="mb-1.5 block text-sm font-medium text-slate-700 dark:text-slate-300"
            >
              Email
            </label>
            <input
              id="auth-email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              className={fieldClass}
            />
          </div>
          <div>
            <label
              htmlFor="auth-password"
              className="mb-1.5 block text-sm font-medium text-slate-700 dark:text-slate-300"
            >
              Password
            </label>
            <input
              id="auth-password"
              type="password"
              autoComplete={mode === 'sign-in' ? 'current-password' : 'new-password'}
              required
              minLength={8}
              maxLength={MAX_PASSWORD_LENGTH}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              className={fieldClass}
            />
            {mode === 'sign-up' && (
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                At least 8 characters.
              </p>
            )}
          </div>

          {error && (
            <p className="rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-sm text-red-700 dark:text-red-300">
              {error}
            </p>
          )}

          {mode === 'sign-up' && signUpStatus?.closed_pilot && (
            <p
              role="status"
              className="rounded-lg border border-teal-500/30 bg-teal-500/10 px-3 py-2 text-sm text-teal-800 dark:text-teal-200"
            >
              {signUpStatus.invite_code_enabled
                ? 'MarketHelm is in a closed pilot. Sign up with an invite code or an invited email address.'
                : 'MarketHelm is in a closed pilot. Only invited email addresses can create an account.'}
            </p>
          )}

          {mode === 'sign-up' && signUpStatus?.invite_code_enabled && (
            <div>
              <label
                htmlFor="auth-invite-code"
                className="mb-1.5 block text-sm font-medium text-slate-700 dark:text-slate-300"
              >
                Invite code
                {!signUpStatus.invite_code_required && (
                  <span className="font-normal text-slate-500 dark:text-slate-400">
                    {' '}
                    (optional if your email was invited)
                  </span>
                )}
              </label>
              <input
                id="auth-invite-code"
                type="text"
                autoComplete="off"
                required={signUpStatus.invite_code_required}
                maxLength={256}
                value={inviteCode}
                onChange={(event) => setInviteCode(event.target.value)}
                className={fieldClass}
              />
            </div>
          )}

          {mode === 'sign-up' && (
            <>
              <p className="text-xs leading-5 text-slate-500 dark:text-slate-400">
                {SIGN_UP_ACKNOWLEDGEMENT}
              </p>
              <label className="flex items-start gap-2 text-sm text-slate-700 dark:text-slate-300">
                <input
                  type="checkbox"
                  required
                  checked={acceptedTerms}
                  onChange={(event) => setAcceptedTerms(event.target.checked)}
                  className="mt-1 h-4 w-4 rounded border-slate-300 text-teal-600 focus:ring-teal-500"
                />
                <span>
                  I agree to the{' '}
                  <Link
                    to="/terms"
                    target="_blank"
                    rel="noopener"
                    className="font-semibold text-teal-700 hover:underline dark:text-teal-300"
                  >
                    Terms of Service
                  </Link>{' '}
                  and{' '}
                  <Link
                    to="/privacy"
                    target="_blank"
                    rel="noopener"
                    className="font-semibold text-teal-700 hover:underline dark:text-teal-300"
                  >
                    Privacy Policy
                  </Link>
                  .
                </span>
              </label>
            </>
          )}

          <button type="submit" disabled={submitting} className="alerts-cta w-full">
            {submitting ? 'Please wait…' : mode === 'sign-in' ? 'Sign in' : 'Create account'}
          </button>
          {mode === 'sign-in' && (
            <Link
              to="/forgot-password"
              className="block text-center text-sm text-teal-600 hover:text-teal-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-500"
            >
              Forgot your password?
            </Link>
          )}
        </form>
      </div>
    </div>
  );
};

export default SignIn;
