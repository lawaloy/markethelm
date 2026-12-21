import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TermsReacceptancePrompt from './TermsReacceptancePrompt';
import type { User } from '../../types';

const authMocks = vi.hoisted(() => ({
  acceptTerms: vi.fn(),
  logout: vi.fn(),
  useAuthImpl: vi.fn(),
}));

vi.mock('../../contexts/AuthContext', () => ({
  useAuth: () => authMocks.useAuthImpl(),
}));

const baseUser: User = {
  id: 'u1',
  email: 'user@example.com',
  created_at: '2026-12-01T00:00:00+00:00',
  terms_version: '2026-12-05-draft',
  current_terms_version: '2027-01-15',
  requires_terms_reacceptance: true,
};

function setAuth(overrides: Record<string, unknown>) {
  authMocks.useAuthImpl.mockReturnValue({
    user: baseUser,
    multiUserEnabled: true,
    acceptTerms: authMocks.acceptTerms,
    logout: authMocks.logout,
    ...overrides,
  });
}

function LocationProbe() {
  const location = useLocation();
  return <span data-testid="location">{location.pathname}</span>;
}

function renderPrompt(path = '/') {
  render(
    <MemoryRouter initialEntries={[path]}>
      <TermsReacceptancePrompt />
      <LocationProbe />
    </MemoryRouter>,
  );
}

describe('TermsReacceptancePrompt', () => {
  beforeEach(() => {
    setAuth({});
    authMocks.acceptTerms.mockResolvedValue(undefined);
    authMocks.logout.mockResolvedValue(undefined);
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('blocks a user on an older version and shows the current version with legal links', () => {
    renderPrompt();
    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(screen.getByText('Our terms have been updated')).toBeTruthy();
    expect(screen.getByText('2027-01-15')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Terms of Service' }).getAttribute('href')).toBe(
      '/terms',
    );
    expect(screen.getByRole('link', { name: 'Privacy Policy' }).getAttribute('href')).toBe(
      '/privacy',
    );
  });

  it('asks users who never accepted to review the terms', () => {
    setAuth({ user: { ...baseUser, terms_version: null } });
    renderPrompt();
    expect(screen.getByText('Please review our terms')).toBeTruthy();
  });

  it('does not show for a user on the current version', () => {
    setAuth({ user: { ...baseUser, requires_terms_reacceptance: false } });
    renderPrompt();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('does not show in local single-user mode or when signed out', () => {
    setAuth({ multiUserEnabled: false });
    renderPrompt();
    expect(screen.queryByRole('dialog')).toBeNull();
    cleanup();
    setAuth({ user: null });
    renderPrompt();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it.each(['/terms', '/privacy'])('steps aside on %s so the documents can be read', (path) => {
    renderPrompt(path);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('requires the checkbox, then accepts the displayed version', async () => {
    renderPrompt();
    const accept = screen.getByRole('button', { name: 'Accept and continue' }) as HTMLButtonElement;
    expect(accept.disabled).toBe(true);
    fireEvent.click(accept);
    expect(authMocks.acceptTerms).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('checkbox'));
    expect(accept.disabled).toBe(false);
    fireEvent.click(accept);
    await waitFor(() => expect(authMocks.acceptTerms).toHaveBeenCalledWith('2027-01-15'));
  });

  it('shows the server error when acceptance fails', async () => {
    authMocks.acceptTerms.mockRejectedValueOnce({
      isAxiosError: true,
      response: {
        status: 409,
        data: {
          detail: 'The Terms of Service or Privacy Policy changed. Review them and try again.',
        },
      },
    });
    renderPrompt();
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: 'Accept and continue' }));
    expect(await screen.findByText(/changed\. Review them and try again/)).toBeTruthy();
  });

  it('offers sign out', async () => {
    renderPrompt();
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    await waitFor(() => expect(authMocks.logout).toHaveBeenCalledTimes(1));
  });
});
