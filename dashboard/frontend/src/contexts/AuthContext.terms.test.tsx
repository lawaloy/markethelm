import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider, useAuth } from './AuthContext';
import { AUTH_TOKEN_KEY, authApi } from '../services/api';

function Probe() {
  const { user, acceptTerms } = useAuth();
  return (
    <div>
      <span data-testid="flag">{String(user?.requires_terms_reacceptance ?? 'none')}</span>
      <button type="button" onClick={() => void acceptTerms('2027-01-15')}>
        accept
      </button>
    </div>
  );
}

describe('AuthProvider terms re-acceptance', () => {
  afterEach(() => {
    cleanup();
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('updates the signed-in user after accepting without a reload', async () => {
    localStorage.setItem(AUTH_TOKEN_KEY, 'token');
    const stale = {
      id: 'u1',
      email: 'user@example.com',
      created_at: '2026-12-01T00:00:00+00:00',
      terms_version: '2026-12-05-draft',
      current_terms_version: '2027-01-15',
      requires_terms_reacceptance: true,
    };
    vi.spyOn(authApi, 'me').mockResolvedValue({ data: stale } as never);
    const accept = vi.spyOn(authApi, 'acceptTerms').mockResolvedValue({
      data: { ...stale, terms_version: '2027-01-15', requires_terms_reacceptance: false },
    } as never);

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId('flag').textContent).toBe('true'));

    fireEvent.click(screen.getByRole('button', { name: 'accept' }));
    await waitFor(() => expect(screen.getByTestId('flag').textContent).toBe('false'));
    expect(accept).toHaveBeenCalledWith('2027-01-15');
  });
});
