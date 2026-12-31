import { render, screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import GravitationalWaves from '../pages/GravitationalWaves';
import { getGWEvents } from '../lib/api';

vi.mock('../lib/api', () => ({ getGWEvents: vi.fn(), seedGWEvents: vi.fn() }));

const event = {
  superevent_id: 'GW251117_213833',
  type_key: 'BBH',
  classification: { BBH: 1 },
  significance: 'confident',
  event_time: '2025-11-17T21:38:33Z',
};

const renderEvent = async (fields) => {
  getGWEvents.mockResolvedValue({ events: [{ ...event, ...fields }], total: 1 });
  render(<GravitationalWaves />);
  await screen.findByText(event.superevent_id);
};

beforeEach(() => vi.clearAllMocks());

it('shows the distance in light-years, labelled, and keeps the Mpc value', async () => {
  await renderEvent({ distance_mpc: 2800, distance_err_mpc: 100 });
  expect(
    screen.getByText(
      /Luminosity distance: about 9\.1 billion light-years \(±330 million light-years\)$/,
    ),
  ).toBeInTheDocument();
  expect(screen.getByText('2800 Mpc')).toBeInTheDocument();
});

it('shows no distance when none is stored', async () => {
  await renderEvent({ distance_mpc: null });
  expect(screen.queryByText(/light-years|Mpc/)).not.toBeInTheDocument();
});
