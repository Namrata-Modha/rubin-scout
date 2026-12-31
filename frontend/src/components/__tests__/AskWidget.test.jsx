/**
 * Source chips under an answer: labelled with the class when the API names one
 * (in `metadata.class_key`), and each distinct label shown once.
 */

import { fireEvent, render as rtlRender, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi } from 'vitest';
import AskWidget from '../AskWidget';
import { askQuestion } from '../../lib/api';

vi.mock('../../lib/api', () => ({ askQuestion: vi.fn() }));

// The widget has a router Link in it, as it does inside <App />.
const render = (ui) => rtlRender(<MemoryRouter>{ui}</MemoryRouter>);

// The shape POST /api/ask returns.
const guide = { source: 'science-guide.md', metadata: { source: 'science-guide.md' } };
const arch = { source: 'architecture.md', metadata: { source: 'architecture.md' } };
const kn = { source: 'cosmos.js', metadata: { source: 'cosmos.js', class_key: 'KN' } };
const sn = { source: 'cosmos.js', metadata: { source: 'cosmos.js', class_key: 'SNIa' } };

async function chipsFor(sources) {
  askQuestion.mockResolvedValue({ answer: 'An answer.', sources });
  render(<AskWidget />);
  fireEvent.click(screen.getByRole('button', { name: 'Open knowledge assistant' }));
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'what is a kilonova?' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  await screen.findByText('An answer.');
  return screen.queryAllByText(/^(science-guide\.md|architecture\.md|cosmos\.js)/)
    .map((chip) => chip.textContent);
}

describe('AskWidget source chips', () => {
  it('shows three chips for six sources with three distinct labels, first seen first', async () => {
    expect(await chipsFor([guide, kn, guide, arch, kn, guide])).toEqual([
      'science-guide.md',
      'cosmos.js — KN',
      'architecture.md',
    ]);
  });

  it('keeps different classes from the same file apart', async () => {
    expect(await chipsFor([kn, sn, kn])).toEqual(['cosmos.js — KN', 'cosmos.js — SNIa']);
  });

  it('copes with a source that has no metadata', async () => {
    expect(await chipsFor([{ source: 'science-guide.md' }])).toEqual(['science-guide.md']);
  });

  it('shows no chips when there are no sources', async () => {
    expect(await chipsFor([])).toEqual([]);
  });
});

describe('AskWidget privacy notice', () => {
  it('tells the visitor where questions go and links to /privacy', () => {
    render(<AskWidget />);
    fireEvent.click(screen.getByRole('button', { name: 'Open knowledge assistant' }));

    expect(screen.getByText(/Questions are sent to Google's Gemini service, which may use them to improve its products\. Please don't enter personal information\./))
      .toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Privacy' })).toHaveAttribute('href', '/privacy');
  });
});

// On phones the round button is hidden while the chat is open, so this is the
// only button that closes it. The layout itself is checked in a real browser.
describe('AskWidget close button', () => {
  it('closes the chat from inside the panel', () => {
    render(<AskWidget />);
    fireEvent.click(screen.getByRole('button', { name: 'Open knowledge assistant' }));
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Open knowledge assistant' })).toBeInTheDocument();
  });
});
