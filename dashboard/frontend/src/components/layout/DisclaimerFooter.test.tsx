import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import DisclaimerFooter from './DisclaimerFooter';
import { INVESTMENT_DISCLAIMER } from '../../utils/disclaimer';

describe('DisclaimerFooter', () => {
  it('renders the investment disclaimer and legal links as page footer', () => {
    render(
      <MemoryRouter>
        <DisclaimerFooter />
      </MemoryRouter>,
    );
    const footer = screen.getByRole('contentinfo');
    expect(footer.textContent).toContain('Not investment advice.');
    expect(footer.textContent).toContain(INVESTMENT_DISCLAIMER);
    expect(screen.getByRole('link', { name: 'Terms of Service' }).getAttribute('href')).toBe(
      '/terms',
    );
    expect(screen.getByRole('link', { name: 'Privacy Policy' }).getAttribute('href')).toBe(
      '/privacy',
    );
  });
});
