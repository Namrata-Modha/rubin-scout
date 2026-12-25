/**
 * The follow-up planner only reports checks that were done, and gives no
 * verdict: GW events with no sky position are listed apart from position
 * matches, an unanswered SIMBAD query is not shown as "no match", and an empty
 * database result is not shown as an empty position.
 */

import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import FollowUpPlanner from '../pages/FollowUpPlanner';
import { getIlmtFollowup, getObservatories } from '../lib/api';

vi.mock('../lib/api', async (importActual) => ({
  ...(await importActual()),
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
  database_matches: [],
  simbad: null,
  simbad_status: 'no_match',
  simbad_message: null,
  gw_coincidence: [],
  gw_not_compared: [],
  visibility: {
    observatory_name: 'Devasthal (ARIES/ILMT)',
    observable: true,
    max_altitude: 55.3,
    dark_start: '2026-12-22T13:15:00+00:00',
    dark_end: '2026-12-23T00:05:00+00:00',
    moon_separation: 34.9,
    observable_hours: 6.8,
  },
};

const runQuery = async (overrides) => {
  getIlmtFollowup.mockResolvedValue({ ...response, ...overrides });
  render(<FollowUpPlanner />);
  await userEvent.type(screen.getByPlaceholderText('83.82'), '88.8');
  await userEvent.type(screen.getByPlaceholderText('22.01'), '7.4');
  await userEvent.type(screen.getByPlaceholderText('60300'), '60000');
  await userEvent.click(screen.getByRole('button', { name: /Run Follow-Up Query/ }));
  await screen.findByText('SIMBAD Cross-match');
};

beforeEach(() => {
  vi.clearAllMocks();
  getObservatories.mockResolvedValue({
    observatories: {
      devasthal: { name: 'Devasthal (ARIES/ILMT)', location: 'Nainital, India' },
      paranal: { name: 'Paranal (VLT)', location: 'Atacama Desert, Chile' },
    },
  });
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

describe('Follow-up planner: no verdict', () => {
  it('shows none, even if an older API still sends one', async () => {
    await runQuery({
      recommendation: 'PRIORITY_FOLLOWUP',
      recommendation_reason: 'A reason.',
    });
    expect(screen.queryByText('A reason.')).not.toBeInTheDocument();
    expect(screen.queryByText(/priority follow-up|go\/no-go|decision support/i)).not.toBeInTheDocument();
  });
});

describe("Follow-up planner: In Rubin Scout's database", () => {
  const row = {
    oid: 'ZTF26aavkpsy',
    broker_source: 'alerce',
    alerce_url: 'https://alerce.online/object/ZTF26aavkpsy',
    classification: 'SNIa',
    classification_probability: 0.9,
    n_detections: 7,
    distance_arcsec: 1,
    first_detection: '2023-02-01T00:00:00Z',
    last_detection: '2023-03-20T00:00:00Z',
    pre_existing: true,
    new_activity: true,
  };
  const FIRST_TAG = 'first stored detection is before your date';
  const LAST_TAG = 'last stored detection is after your date';

  it('says what an empty result does and does not mean', async () => {
    await runQuery({});
    expect(screen.getByText("In Rubin Scout's database")).toBeInTheDocument();
    expect(screen.getByText(/object stored within 5″.*ZTF was not queried/)).toBeInTheDocument();
    expect(screen.getByText(/does not mean the position is empty/)).toBeInTheDocument();
    expect(screen.queryByText(/ZTF history/i)).not.toBeInTheDocument();
  });

  it('labels an ALeRCE row and links to it', async () => {
    await runQuery({ database_matches: [row] });
    expect(screen.getByText('Source: ALeRCE')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /View on ALeRCE/ })).toHaveAttribute('href', row.alerce_url);
    expect(screen.getByText(FIRST_TAG)).toBeInTheDocument();
    expect(screen.getByText(LAST_TAG)).toBeInTheDocument();
    expect(screen.getByText(/7 detections stored/)).toBeInTheDocument();
  });

  it('labels a TNS row, without an ALeRCE link or a detection count', async () => {
    await runQuery({
      database_matches: [
        { ...row, oid: 'AT2026frd', broker_source: 'tns', alerce_url: null, n_detections: 1 },
      ],
    });
    expect(screen.getByText('Source: TNS')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /View on ALeRCE/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/\d+ detections stored/)).not.toBeInTheDocument();
    // stored as midnight UTC: must not become 31 Jan in a western time zone
    expect(screen.getByText(/Discovered: 01 Feb 2023 \(the only date stored\)/)).toBeInTheDocument();
  });

  it('says that a missing tag does not mean the source was quiet', async () => {
    await runQuery({ database_matches: [{ ...row, pre_existing: false, new_activity: false }] });
    expect(screen.queryByText(FIRST_TAG)).not.toBeInTheDocument();
    expect(screen.queryByText(LAST_TAG)).not.toBeInTheDocument();
    expect(screen.getByText(/A missing tag does not mean the source was quiet/)).toBeInTheDocument();
  });
});

describe('Follow-up planner: visibility', () => {
  it('shows the dates of the dark window', async () => {
    await runQuery({});
    expect(screen.getByText(/22 Dec 13:15 UTC – 23 Dec 00:05 UTC/)).toBeInTheDocument();
    expect(screen.getByText('55.3°')).toBeInTheDocument();
  });

  it('handles a night with no darkness', async () => {
    await runQuery({
      visibility: {
        ...response.visibility,
        observable: false,
        max_altitude: null,
        dark_start: null,
        dark_end: null,
        observable_hours: 0,
      },
    });
    expect(screen.getByText('No astronomical darkness this night')).toBeInTheDocument();
    expect(screen.queryByText('—°')).not.toBeInTheDocument();
  });
});

describe('Follow-up planner: reproducible query', () => {
  const command = () => screen.getByText(/^curl /).textContent;

  it('keeps the parameters of the shown result when the form is edited', async () => {
    await runQuery({});
    const before = command();
    expect(before).toContain('ra=88.8&dec=7.4&mjd=60000&radius_arcsec=5&observatory_key=devasthal');

    await userEvent.type(screen.getByPlaceholderText('83.82'), '1');
    await userEvent.selectOptions(screen.getByRole('combobox'), 'paranal');
    expect(command()).toBe(before);
    expect(screen.getByText(/Visibility depends on the date this is run/)).toBeInTheDocument();
  });

  it('includes the custom site', async () => {
    getIlmtFollowup.mockResolvedValue(response);
    render(<FollowUpPlanner />);
    await userEvent.type(screen.getByPlaceholderText('83.82'), '88.8');
    await userEvent.type(screen.getByPlaceholderText('22.01'), '7.4');
    await userEvent.type(screen.getByPlaceholderText('60300'), '60000');
    await userEvent.selectOptions(screen.getByRole('combobox'), 'custom');
    await userEvent.type(screen.getByPlaceholderText('29.36'), '10');
    await userEvent.type(screen.getByPlaceholderText('79.69'), '20');
    await userEvent.click(screen.getByRole('button', { name: /Run Follow-Up Query/ }));
    await screen.findByText('SIMBAD Cross-match');
    expect(command()).toContain('observatory_key=custom&obs_lat=10&obs_lon=20&obs_elevation=0');
  });
});
