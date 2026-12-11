import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect } from 'vitest';
import Privacy from '../Privacy';

describe('Privacy page', () => {
  it('renders its headings, date and the Google free-tier sentence', () => {
    render(<MemoryRouter><Privacy /></MemoryRouter>);

    expect(screen.getByRole('heading', { level: 1, name: 'Privacy' })).toBeInTheDocument();
    for (const name of [
      'The site',
      'The chat assistant',
      'Messages about self-harm',
      'Hosting and rate limits',
      'Fonts and links',
      'Contact',
    ]) {
      expect(screen.getByRole('heading', { level: 2, name })).toBeInTheDocument();
    }
    expect(screen.getByText('Last updated: 2026-12-11')).toBeInTheDocument();
    expect(screen.getByText(/Under Google's terms for the free tier, Google may use submitted content to improve its products, and human reviewers may read it\./))
      .toBeInTheDocument();
    expect(screen.getByRole('link', { name: "Google's terms" }))
      .toHaveAttribute('href', 'https://ai.google.dev/gemini-api/terms');
    expect(screen.getByRole('link', { name: /github\.com\/Namrata-Modha\/rubin-scout\/issues/ }))
      .toHaveAttribute('href', 'https://github.com/Namrata-Modha/rubin-scout/issues');
  });

  it('makes no claim of legal compliance', () => {
    render(<MemoryRouter><Privacy /></MemoryRouter>);
    expect(document.body.textContent).not.toMatch(/GDPR|CCPA|compliant|compliance/i);
  });
});
