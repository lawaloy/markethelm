import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import LegalPage from './LegalPage';

const legalMocks = vi.hoisted(() => ({ getDocument: vi.fn() }));

vi.mock('../services/api', () => ({
  legalApi: { getDocument: legalMocks.getDocument },
}));

describe('LegalPage', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('renders the served document with a draft banner and cross-link', async () => {
    legalMocks.getDocument.mockResolvedValueOnce({
      data: {
        kind: 'terms',
        title: 'Terms of Service',
        version: '2026-12-05-draft',
        draft: true,
        unset_settings: ['MARKETHELM_OPERATOR_NAME'],
        blocks: [
          { type: 'heading', text: 'Not investment advice' },
          { type: 'paragraph', text: '**Account details.** Your email address.' },
          { type: 'list', items: ['first', 'second'] },
        ],
      },
    });

    render(
      <MemoryRouter>
        <LegalPage kind="terms" />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: 'Terms of Service' })).toBeTruthy();
    expect(legalMocks.getDocument).toHaveBeenCalledWith('terms');
    expect(screen.getByRole('note').textContent).toContain('Draft pending legal review');
    expect(screen.getByText('Account details.').tagName).toBe('STRONG');
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    expect(screen.getByRole('link', { name: 'Privacy Policy' }).getAttribute('href')).toBe(
      '/privacy',
    );
  });

  it('shows an error when the document cannot load', async () => {
    legalMocks.getDocument.mockRejectedValueOnce(new Error('offline'));
    render(
      <MemoryRouter>
        <LegalPage kind="privacy" />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());
  });
});
