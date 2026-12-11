import { render, screen } from '@testing-library/react';
import { afterEach, describe, it, expect } from 'vitest';
import App from '../App';

// <App /> owns its BrowserRouter, so pick the route through the address.
function renderAt(path) {
  window.history.pushState({}, '', path);
  return render(<App />);
}

afterEach(() => window.history.pushState({}, '', '/'));

describe('routes', () => {
  it('/privacy renders the privacy page', () => {
    renderAt('/privacy');
    expect(screen.getByRole('heading', { level: 1, name: 'Privacy' })).toBeInTheDocument();
    expect(screen.getByText('Last updated: 2026-12-11')).toBeInTheDocument();
  });

  it('an unknown route says "Page not found" and links home', () => {
    renderAt('/no-such-page');
    expect(screen.getByText('Page not found')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to the dashboard' })).toHaveAttribute('href', '/');
  });

  it('the site-wide footer has a Privacy link on every page', () => {
    renderAt('/no-such-page');
    const footerLink = screen
      .getAllByRole('link', { name: 'Privacy' })
      .find((a) => a.closest('footer'));
    expect(footerLink).toHaveAttribute('href', '/privacy');
  });
});
