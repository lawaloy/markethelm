import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import SignIn from './SignIn';
import { SIGN_UP_ACKNOWLEDGEMENT } from '../utils/disclaimer';

const authMocks = vi.hoisted(() => ({
  login: vi.fn(),
  register: vi.fn(),
  useAuthImpl: vi.fn(() => ({
    login: authMocks.login,
    register: authMocks.register,
    multiUserEnabled: true,
    loading: false,
  })),
}));

vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => authMocks.useAuthImpl(),
}));

const legalMocks = vi.hoisted(() => ({
  getIndex: vi.fn(),
}));

vi.mock('../services/api', () => ({
  legalApi: { getIndex: legalMocks.getIndex },
}));

function LocationProbe() {
  const location = useLocation();
  return <span data-testid="location">{location.pathname + location.search}</span>;
}

describe('SignIn registration and recovery entry', () => {
  beforeEach(() => {
    authMocks.useAuthImpl.mockReturnValue({
      login: authMocks.login,
      register: authMocks.register,
      multiUserEnabled: true,
      loading: false,
    });
    authMocks.login.mockResolvedValue(undefined);
    authMocks.register.mockResolvedValue(undefined);
    legalMocks.getIndex.mockResolvedValue({
      data: { version: 'terms-v1', documents: ['terms', 'privacy'] },
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('links forgot-password from sign-in and hides it on sign-up', () => {
    render(
      <MemoryRouter initialEntries={['/sign-in']}>
        <SignIn />
      </MemoryRouter>,
    );

    expect(screen.getByRole('link', { name: 'Forgot your password?' }).getAttribute('href')).toBe(
      '/forgot-password',
    );

    fireEvent.click(screen.getByRole('button', { name: 'Sign up' }));
    expect(screen.queryByRole('link', { name: 'Forgot your password?' })).toBeNull();
  });

  it('shows the investment-advice acknowledgement only on sign-up', () => {
    render(
      <MemoryRouter initialEntries={['/sign-in']}>
        <SignIn />
      </MemoryRouter>,
    );

    expect(screen.queryByText(SIGN_UP_ACKNOWLEDGEMENT)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Sign up' }));
    expect(screen.getByText(SIGN_UP_ACKNOWLEDGEMENT)).toBeTruthy();
  });

  it('stays on sign-in and shows API detail when registration fails', async () => {
    authMocks.register.mockRejectedValueOnce({
      isAxiosError: true,
      response: { data: { detail: 'An account with this email already exists.' } },
    });
    render(
      <MemoryRouter initialEntries={['/sign-in?return=%2Falerts']}>
        <SignIn />
        <LocationProbe />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Sign up' }));
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'user@example.com' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password123' } });
    await waitFor(() => expect(legalMocks.getIndex).toHaveBeenCalled());
    fireEvent.click(screen.getByRole('checkbox', { name: /I agree to the Terms of Service/ }));
    fireEvent.submit(screen.getByRole('form', { name: 'Authentication form' }));

    await waitFor(() => {
      expect(screen.getByText('An account with this email already exists.')).toBeTruthy();
    });
    expect(authMocks.register).toHaveBeenCalledWith('user@example.com', 'password123', 'terms-v1');
    expect(authMocks.login).not.toHaveBeenCalled();
    expect(screen.getByTestId('location').textContent).toBe('/sign-in?return=%2Falerts');
  });

  it('requires accepting the terms before registering and links both documents', async () => {
    render(
      <MemoryRouter initialEntries={['/sign-in']}>
        <SignIn />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Sign up' }));
    expect(screen.getByRole('link', { name: 'Terms of Service' }).getAttribute('href')).toBe(
      '/terms',
    );
    expect(screen.getByRole('link', { name: 'Privacy Policy' }).getAttribute('href')).toBe(
      '/privacy',
    );
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'user@example.com' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password123' } });
    fireEvent.submit(screen.getByRole('form', { name: 'Authentication form' }));

    await waitFor(() => {
      expect(
        screen.getByText('Accept the Terms of Service and Privacy Policy to create an account.'),
      ).toBeTruthy();
    });
    expect(authMocks.register).not.toHaveBeenCalled();
  });
});
