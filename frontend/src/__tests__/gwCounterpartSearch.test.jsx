/**
 * The GW counterpart search is switched off (the backend needs skymap data
 * that is not ingested yet): the button is disabled and makes no request, the
 * reason is shown, and the stored candidate count still renders.
 */

import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import GravitationalWaves from '../pages/GravitationalWaves';
import { getGWEvents, seedGWEvents } from '../lib/api';

vi.mock('../lib/api', () => ({
  getGWEvents: vi.fn(),
  seedGWEvents: vi.fn(),
  crossMatchGWEvent: vi.fn(),
}));

const EXPLANATION = 'Counterpart search needs skymap data, which Rubin Scout does not ingest yet.';

const event = {
  superevent_id: 'S250101a',
  type_key: 'BNS',
  significance: 'confident',
  description: 'A test event',
  event_time: '2025-01-01T00:00:00Z',
  distance_mpc: 100,
  area_90_deg2: 50,
  n_candidates: 3,
};

beforeEach(() => {
  vi.clearAllMocks();
  getGWEvents.mockResolvedValue({ events: [event], total: 1 });
});

const openEvent = async () => {
  render(
    <MemoryRouter>
      <GravitationalWaves />
    </MemoryRouter>,
  );
  await userEvent.click(await screen.findByText('S250101a'));
};

describe('GW counterpart search', () => {
  it('shows a disabled search button and the explanation', async () => {
    await openEvent();
    const button = screen.getByRole('button', { name: /Search for optical counterparts/ });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('disabled');
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByText(EXPLANATION)).toBeInTheDocument();
  });

  it('makes no request when the button is clicked', async () => {
    const { crossMatchGWEvent } = await import('../lib/api');
    await openEvent();
    await userEvent.click(screen.getByRole('button', { name: /Search for optical counterparts/ }));
    expect(crossMatchGWEvent).not.toHaveBeenCalled();
    expect(seedGWEvents).not.toHaveBeenCalled();
    expect(screen.queryByText(/API error|422/)).not.toBeInTheDocument();
  });

  it('still shows the stored candidate count on the event', async () => {
    await openEvent();
    expect(screen.getByText(/3 candidate counterpart\(s\) found/)).toBeInTheDocument();
  });
});
