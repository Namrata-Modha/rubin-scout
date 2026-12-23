/**
 * The follow-up planner only reports checks that were done: GW events with no
 * sky position are listed apart from position matches, and an unanswered
 * SIMBAD query is not shown as "no match".
 */

import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import FollowUpPlanner from '../pages/FollowUpPlanner';
import { getIlmtFollowup, getObservatories } from '../lib/api';

vi.mock('../lib/api', () => ({
  getObservatories: vi.fn(),
  getIlmtFollowup: vi.fn(),
}));

const NOTE = 'happened in the previous 30 days; sky position not compared';
const UNAVAILABLE = 'SIMBAD unavailable, not checked';
const NO_MATCH = 'No known catalog object within search radius.';
const NO_GW_MATCH = /No GW event in the 30 days before this observation has a known sky/;

const gwEvent = {
  superevent_id: 'GW230101',
  event_time: '2023-01-01T00:00:00Z',
  classification: { BBH: 1 },
};

const response = {
  query: { ra: 88.8, dec: 7.4, mjd: 60000, radius_arcsec: 5 },
  ztf_history: [],
  simbad: null,
  simbad_status: 'no_match',
  simbad_message: null,
  gw_coincidence: [],
  gw_not_compared: [],
  visibility_devasthal: { observatory_name: 'Devasthal', observable: true },
  recommendation: 'NEEDS_MORE_DATA',
  recommendation_reason: 'A reason.',
};

const runQuery = async (overrides) => {
  getIlmtFollowup.mockResolvedValue({ ...response, ...overrides });
  render(<FollowUpPlanner />);
  await userEvent.type(screen.getByPlaceholderText('83.82'), '88.8');
  await userEvent.type(screen.getByPlaceholderText('22.01'), '7.4');
  await userEvent.type(screen.getByPlaceholderText('60300'), '60000');
  await userEvent.click(screen.getByRole('button', { name: /Run Follow-Up Query/ }));
  await screen.findByText('A reason.');
};

beforeEach(() => {
  vi.clearAllMocks();
  getObservatories.mockResolvedValue({ observatories: {} });
});

describe('Follow-up planner: GW events', () => {
  it('lists an event with no sky position as not compared', async () => {
    await runQuery({ gw_not_compared: [{ ...gwEvent, note: NOTE }] });
    expect(screen.getByText('GW230101')).toBeInTheDocument();
    expect(screen.getByText(NOTE)).toBeInTheDocument();
    expect(screen.getByText('not compared')).toBeInTheDocument();
    expect(screen.getByText(NO_GW_MATCH)).toBeInTheDocument();
    expect(screen.queryByText('position matched')).not.toBeInTheDocument();
  });

  it('shows a matched event with its separation', async () => {
    await runQuery({
      gw_coincidence: [
        { ...gwEvent, localized: true, separation_deg: 2, credible_radius_deg: 5.64 },
      ],
    });
    expect(screen.getByText('position matched')).toBeInTheDocument();
    expect(screen.getByText(/2° from centroid/)).toBeInTheDocument();
    expect(screen.queryByText(NO_GW_MATCH)).not.toBeInTheDocument();
    expect(screen.queryByText('not compared')).not.toBeInTheDocument();
  });
});

describe('Follow-up planner: SIMBAD', () => {
  it('says "no known object" when SIMBAD answered with no match', async () => {
    await runQuery({});
    expect(screen.getByText(NO_MATCH)).toBeInTheDocument();
    expect(screen.queryByText(UNAVAILABLE)).not.toBeInTheDocument();
  });

  it('says it was not checked when no host answered', async () => {
    await runQuery({ simbad_status: 'unavailable', simbad_message: UNAVAILABLE });
    expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument();
    expect(screen.queryByText(NO_MATCH)).not.toBeInTheDocument();
  });

  it('does not claim "no match" when the response has no status', async () => {
    await runQuery({ simbad_status: undefined, simbad_message: undefined });
    expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument();
    expect(screen.queryByText(NO_MATCH)).not.toBeInTheDocument();
  });
});
