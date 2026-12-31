import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { MemoryRouter, useNavigate } from 'react-router-dom';
import Header from '../Header';

// jsdom applies no Tailwind CSS, so both layouts are "visible" here. Which one
// shows at which width is checked in a real browser, not in this file.

const LINKS = [
  ['Dashboard', '/'],
  ['Live Sky', '/live-sky'],
  ['GW Events', '/gravitational-waves'],
  ['Follow-Up Planner', '/followup'],
  ['API Docs', expect.stringMatching(/\/docs$/)],
  ['GitHub', 'https://github.com/Namrata-Modha/rubin-scout'],
];

let goTo;
function Navigator() {
  goTo = useNavigate();
  return null;
}

function renderHeader(path = '/') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Header />
      <Navigator />
      <a href="#after">after the header</a>
    </MemoryRouter>
  );
}

const menuButton = () => screen.getByRole('button', { name: /^(Open|Close) menu$/ });
const panel = () => document.getElementById(menuButton().getAttribute('aria-controls'));
const desktopNav = () => screen.getAllByRole('navigation').find((nav) => nav !== panel());

function expectOpen() {
  expect(panel()).toBeVisible();
  expect(menuButton()).toHaveAttribute('aria-expanded', 'true');
  expect(menuButton()).toHaveAccessibleName('Close menu');
}

function expectClosed() {
  expect(panel()).not.toBeVisible();
  expect(menuButton()).toHaveAttribute('aria-expanded', 'false');
  expect(menuButton()).toHaveAccessibleName('Open menu');
}

async function openMenu(path) {
  const user = userEvent.setup();
  renderHeader(path);
  await user.click(menuButton());
  expectOpen();
  return user;
}

function expectAllLinks(nav) {
  const links = within(nav).getAllByRole('link');
  expect(links).toHaveLength(LINKS.length);
  LINKS.forEach(([name, href], i) => {
    expect(links[i]).toHaveAccessibleName(name);
    expect(links[i].getAttribute('href')).toEqual(href);
  });
}

describe('Header links', () => {
  it('has all six links in the desktop nav', () => {
    renderHeader();
    expectAllLinks(desktopNav());
  });

  it('has the same six links in the phone menu, GitHub as a word', async () => {
    await openMenu();
    expectAllLinks(panel());
    expect(within(panel()).getByText('GitHub')).toBeInTheDocument();
  });

  it('opens external links in a new tab without a referrer, in both layouts', async () => {
    await openMenu();
    const external = screen.getAllByRole('link', { name: /^(API Docs|GitHub)$/ });
    expect(external).toHaveLength(4);
    external.forEach((link) => {
      expect(link).toHaveAttribute('rel', 'noopener noreferrer');
      expect(link).toHaveAttribute('target', '_blank');
    });
  });
});

describe('phone menu', () => {
  it('starts closed, then opens and closes with the button', async () => {
    const user = userEvent.setup();
    renderHeader();
    expectClosed();
    await user.click(menuButton());
    expectOpen();
    await user.click(menuButton());
    expectClosed();
  });

  it('closes on Escape and returns focus to the button', async () => {
    const user = await openMenu();
    await user.tab();
    expect(within(panel()).getByRole('link', { name: 'Dashboard' })).toHaveFocus();
    await user.keyboard('{Escape}');
    expectClosed();
    expect(menuButton()).toHaveFocus();
  });

  it('ignores Escape while closed', async () => {
    const user = userEvent.setup();
    renderHeader();
    await user.keyboard('{Escape}');
    expectClosed();
    expect(menuButton()).not.toHaveFocus();
  });

  it('closes when a link is chosen', async () => {
    const user = await openMenu();
    await user.click(within(panel()).getByRole('link', { name: 'Live Sky' }));
    expectClosed();
  });

  it('closes when the link of the page already open is chosen', async () => {
    const user = await openMenu('/followup');
    await user.click(within(panel()).getByRole('link', { name: 'Follow-Up Planner' }));
    expectClosed();
  });

  it('closes when an external link is chosen', async () => {
    const user = await openMenu();
    const link = within(panel()).getByRole('link', { name: 'GitHub' });
    link.addEventListener('click', (e) => e.preventDefault()); // jsdom cannot open a tab
    await user.click(link);
    expectClosed();
  });

  it('closes when the page changes some other way', async () => {
    await openMenu();
    act(() => goTo('/privacy'));
    expectClosed();
  });

  it('cannot be reached with Tab while closed', async () => {
    const user = userEvent.setup();
    renderHeader();
    act(() => menuButton().focus());
    await user.tab();
    expect(screen.getByRole('link', { name: 'after the header' })).toHaveFocus();
  });

  describe('when the screen grows', () => {
    let listeners;
    beforeEach(() => {
      listeners = new Set();
      window.matchMedia = vi.fn(() => ({
        addEventListener: (_type, fn) => listeners.add(fn),
        removeEventListener: (_type, fn) => listeners.delete(fn),
      }));
    });
    afterEach(() => {
      delete window.matchMedia;
    });

    it('closes at 768px and stops listening', async () => {
      await openMenu();
      expect(window.matchMedia).toHaveBeenCalledWith('(min-width: 768px)');
      expect(listeners.size).toBe(1);
      act(() => listeners.forEach((fn) => fn({ matches: true })));
      expectClosed();
      expect(listeners.size).toBe(0);
    });
  });
});

describe('current page in the phone menu', () => {
  it.each([
    ['/', 'Dashboard'],
    ['/alert/ZTF26acpfsqd', 'Dashboard'],
    ['/live-sky', 'Live Sky'],
    ['/live-sky/171409529151422495', 'Live Sky'],
    ['/gravitational-waves', 'GW Events'],
    ['/followup', 'Follow-Up Planner'],
  ])('%s is marked as %s only', async (path, name) => {
    await openMenu(path);
    const current = within(panel())
      .getAllByRole('link')
      .filter((link) => link.hasAttribute('aria-current'));
    expect(current).toHaveLength(1);
    expect(current[0]).toHaveAccessibleName(name);
    expect(current[0]).toHaveAttribute('aria-current', 'page');
  });

  it.each(['/privacy', '/no-such-page'])('%s marks no link', async (path) => {
    await openMenu(path);
    expect(panel().querySelector('[aria-current]')).toBeNull();
  });
});
