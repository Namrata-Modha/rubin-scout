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
const NO_MATCH = 'No known catalog object within 10″.';
const NO_GW_MATCH = /No GW event in the 30 days before this observation has a known sky/;

const gwEvent = {
  superevent_id: 'GW230101',
  event_time: '2023-01-01T00:00:00Z',
  classification: { BBH: 1 },
};

const response = {
  query: { ra: 88.8, dec: 7.4, mjd: 60000, radius_arcsec: 5 },
  database_matches: [],
  database_matches_truncated: false,
  simbad: null,
  simbad_status: 'no_match',
  simbad_message: null,
  simbad_host: 'simbad.harvard.edu',
  simbad_radius_arcsec: 10,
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
  it('says once, above the list, that events were not compared', async () => {
    await runQuery({
      gw_not_compared: [
        { ...gwEvent, superevent_id: 'GW230102', note: NOTE },
        { ...gwEvent, note: NOTE },
      ],
    });
    const heading = screen.getByText(/not compared/i);
    const rows = screen.getAllByText(/^GW2301/);
    expect(rows.map((r) => r.textContent)).toEqual(['GW230102', 'GW230101']);
    expect(heading.compareDocumentPosition(rows[0])).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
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
    expect(screen.queryByText(/not compared/i)).not.toBeInTheDocument();
  });

  it('says the type is inferred from the masses, without a percentage', async () => {
    await runQuery({
      gw_not_compared: [gwEvent, { ...gwEvent, superevent_id: 'GW230102', classification: {} }],
    });
    expect(screen.getByText(/Type inferred from the measured masses/)).toHaveTextContent(
      /two black holes merging \(BBH\)$/
    );
    expect(screen.getByText('Type not measured')).toBeInTheDocument();
    expect(screen.queryByText(/100%|Dominant type/)).not.toBeInTheDocument();
  });

  it.each([
    ['NSBH', 'a black hole and a neutron star merging (NSBH)'],
    ['BNS', 'two neutron stars merging (BNS)'],
    ['Other', 'Other'],
  ])('spells out %s', async (code, label) => {
    await runQuery({ gw_not_compared: [{ ...gwEvent, classification: { [code]: 1 } }] });
    expect(screen.getByText(label)).toBeInTheDocument();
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

describe('Follow-up planner: SIMBAD match', () => {
  const simbad = {
    name: '* alf Ori', type: 's*r', type_description: 'Red Supergiant', distance_arcsec: 0.14,
  };

  it('links to the host that answered and shows the radius searched', async () => {
    await runQuery({ simbad_status: 'match', simbad });
    expect(screen.getByRole('link', { name: /View in SIMBAD/ })).toHaveAttribute(
      'href',
      'https://simbad.harvard.edu/simbad/sim-id?Ident=*%20alf%20Ori'
    );
    expect(screen.getByText('Nearest object within 10″.')).toBeInTheDocument();
    expect(screen.getByText('Red Supergiant (s*r)')).toBeInTheDocument();
  });

  it.each([null, undefined])('shows an unknown code alone (description %s)', async (none) => {
    await runQuery({ simbad_status: 'match', simbad: { ...simbad, type_description: none } });
    expect(screen.getByText('s*r')).toBeInTheDocument();
  });

  it('says so when SIMBAD gives no type', async () => {
    await runQuery({ simbad_status: 'match', simbad: { ...simbad, type: null } });
    expect(screen.getByText('Not given by SIMBAD')).toBeInTheDocument();
  });
});

describe('Follow-up planner: IAU star name', () => {
  const iau_star = { name: 'Betelgeuse', designation: 'HR 2061', distance_arcsec: 0.18 };

  it('names the star apart from SIMBAD, which stays "not checked"', async () => {
    await runQuery({ iau_star, simbad_status: 'unavailable', simbad_message: UNAVAILABLE });
    const star = screen.getByText('Betelgeuse, 0.2 arcsec away');
    const heading = screen.getByRole('heading', { name: /IAU star name/ });
    expect(heading.parentElement).toContainElement(star);
    expect(heading.parentElement).not.toHaveTextContent(UNAVAILABLE);
    expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument();
  });

  it.each([null, undefined])('shows nothing without a star (%s)', async (none) => {
    await runQuery({ iau_star: none });
    expect(screen.queryByRole('heading', { name: /IAU star name/ })).not.toBeInTheDocument();
  });
});

describe('Follow-up planner: names and sources', () => {
  it('spells out the ILMT before using the short form', () => {
    const { container } = render(<FollowUpPlanner />);
    const text = container.textContent;
    const spelledOut = text.indexOf('International Liquid Mirror Telescope (ILMT)');
    expect(spelledOut).toBeGreaterThan(-1);
    expect(text.indexOf('ILMT')).toBeGreaterThan(spelledOut);
  });

  it('credits the IAU list and SIMBAD, with links', () => {
    const { container } = render(<FollowUpPlanner />);
    expect(screen.getByRole('link', { name: 'IAU Catalog of Star Names' })).toHaveAttribute(
      'href', 'https://www.pas.rochester.edu/~emamajek/WGSN/IAU-CSN.txt'
    );
    expect(screen.getByRole('link', { name: 'SIMBAD' })).toHaveAttribute(
      'href', 'https://simbad.cds.unistra.fr'
    );
    expect(screen.getByRole('link', { name: /Wenger et al\. 2000/ })).toHaveAttribute(
      'href', 'https://doi.org/10.1051/aas:2000332'
    );
    expect(container).toHaveTextContent(/version 2022-04-04, Creative Commons Attribution, converted to JSON/);
    expect(container).toHaveTextContent(/operated at CDS, Strasbourg, France/);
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

  it.each([
    [{ tns_classified: true }, 'classified'],
    [{ tns_classified: false, classification: null }, 'not yet classified'],
    [
      { tns_classified: true, classification: null, sub_classification: 'Galaxy' },
      'classified (Galaxy)',
    ],
  ])('shows a TNS status instead of a percentage: %o', async (fields, label) => {
    await runQuery({
      database_matches: [{ ...row, broker_source: 'tns', classification_probability: 1, ...fields }],
    });
    expect(screen.getByText(label)).toBeInTheDocument();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });

  it('keeps the classifier score of an ALeRCE row', async () => {
    await runQuery({ database_matches: [row] });
    expect(screen.getByText('90%')).toBeInTheDocument();
  });

  it('says when only the nearest 50 are shown', async () => {
    const matches = Array.from({ length: 50 }, (_, i) => ({ ...row, oid: `ZTF${i}` }));
    await runQuery({ database_matches: matches, database_matches_truncated: true });
    expect(screen.getByText(/More than 50 objects.*Only the nearest 50 are shown/)).toBeInTheDocument();
    expect(screen.queryByText('50 matches')).not.toBeInTheDocument();
  });

  it('does not say so when everything is shown', async () => {
    await runQuery({ database_matches: [row] });
    expect(screen.queryByText(/Only the nearest/)).not.toBeInTheDocument();
    expect(screen.getByText('1 match')).toBeInTheDocument();
  });

  it('says that a missing tag does not mean the source was quiet', async () => {
    await runQuery({ database_matches: [{ ...row, pre_existing: false, new_activity: false }] });
    expect(screen.queryByText(FIRST_TAG)).not.toBeInTheDocument();
    expect(screen.queryByText(LAST_TAG)).not.toBeInTheDocument();
    expect(screen.getByText(/A missing tag does not mean the source was quiet/)).toBeInTheDocument();
  });
});

describe('Follow-up planner: visibility', () => {
  it('says at the selector and in the result that the ILMT cannot point', async () => {
    const note = /ILMT cannot point.*does not mean the ILMT can observe the target/;
    await runQuery({});
    expect(screen.getAllByText(note)).toHaveLength(2);

    // the shown result is still the one for Devasthal
    await userEvent.selectOptions(screen.getByRole('combobox'), 'paranal');
    expect(screen.getAllByText(note)).toHaveLength(1);
    await userEvent.click(screen.getByRole('button', { name: /Run Follow-Up Query/ }));
    await screen.findByText('SIMBAD Cross-match');
    expect(screen.queryByText(note)).not.toBeInTheDocument();
  });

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
