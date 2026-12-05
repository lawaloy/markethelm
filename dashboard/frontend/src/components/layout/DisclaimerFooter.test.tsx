import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import DisclaimerFooter from './DisclaimerFooter';
import { INVESTMENT_DISCLAIMER } from '../../utils/disclaimer';

describe('DisclaimerFooter', () => {
  it('renders the investment disclaimer as page footer', () => {
    render(<DisclaimerFooter />);
    const footer = screen.getByRole('contentinfo');
    expect(footer.textContent).toContain('Not investment advice.');
    expect(footer.textContent).toContain(INVESTMENT_DISCLAIMER);
  });
});
