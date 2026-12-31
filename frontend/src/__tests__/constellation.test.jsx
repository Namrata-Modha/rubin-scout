/**
 * The constellation label comes from the server (`constellation` on each alert).
 * It is shown wherever the site names one, hidden when it is null or missing, and
 * nothing in the browser guesses a replacement.
 */

import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AlertTable from '../components/AlertTable';
import AlertDetail from '../pages/AlertDetail';
import LiveAlertDetail from '../pages/LiveAlertDetail';
import LiveSky from '../pages/LiveSky';
import { getAlertSummary } from '../lib/cosmos';
import { getAlertDetail, getLiveAlertDetail, getLiveAlerts, getLiveClassifications } from '../lib/api';

vi.mock('../lib/api', () => ({
  askQuestion: vi.fn(),
  getAlertDetail: vi.fn(),
  getLiveAlertDetail: vi.fn(),
  getLiveAlerts: vi.fn(),
  getLiveClassifications: vi.fn(),
  getRubinHistory: () => new Promise(() => {}),
  rubinImageUrl: () => '',
  rubinSkyUrl: () => '',
}));
// Heavy, and nothing to do with the label.
vi.mock('../components/SkyMap', () => ({ default: () => null }));
vi.mock('../components/LightCurveChart', () => ({ default: () => null }));
vi.mock('../components/VisibilityCard', () => ({ default: () => null }));
vi.mock('../components/CosmicAnimation', () => ({ default: () => null }));

beforeEach(() => vi.clearAllMocks());

const inRouter = (ui, path = '/') => render(<MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>);

const objectRow = (extra = {}) => ({
  oid: 'ZTF26aavkpsy', ra: 88.7929, dec: 7.4071, classification: 'SNIa',
  n_detections: 3, broker_source: 'alerce', last_detection: null, first_detection: null,
  ...extra,
});

// ── The summary sentence ──────────────────────────────────────────────────────

describe('getAlertSummary', () => {
  it('names the server constellation', () => {
    expect(getAlertSummary(objectRow({ constellation: 'Orion' }))).toContain('in Orion');
  });

  it.each([null, undefined, ''])('leaves the place out when it is %j', (value) => {
    const summaries = [
      getAlertSummary(objectRow({ constellation: value })),
      getAlertSummary(objectRow({ constellation: value, classification: null })),
      getAlertSummary(objectRow({ constellation: value, classification: 'TDE' })),
      getAlertSummary(objectRow({ constellation: value, classification: 'AGN' })),
      getAlertSummary(objectRow({ constellation: value, classification: 'KN' })),
    ];
    for (const text of summaries) {
      expect(text).not.toMatch(/\bin (undefined|null)\b|undefined|null/);
      expect(text).not.toMatch(/ in \./);
    }
  });
});

// ── The alert list (dashboard) ────────────────────────────────────────────────

describe('AlertTable', () => {
  it('shows the label the server sent', () => {
    inRouter(<AlertTable alerts={[objectRow({ constellation: 'Orion' })]} />);
    expect(screen.getByText('📍 Orion')).toBeInTheDocument();
  });

  it('hides the label when the server sent null, and when it sent nothing', () => {
    inRouter(
      <AlertTable
        alerts={[objectRow({ constellation: null }), objectRow({ oid: 'ZTF26aaaaaaa' })]}
      />,
    );
    expect(screen.queryByText(/📍/)).toBeNull();
    expect(screen.queryByText(/undefined|null/)).toBeNull();
  });

  it('does not work one out from RA and Dec itself', () => {
    // These coordinates are in Orion, but the server said nothing.
    inRouter(<AlertTable alerts={[objectRow()]} />);
    expect(screen.queryByText(/Orion/)).toBeNull();
  });
});

// ── Object detail ─────────────────────────────────────────────────────────────

function renderObjectDetail(object) {
  getAlertDetail.mockResolvedValue({ object, light_curve: [], probabilities: [] });
  return inRouter(
    <Routes><Route path="/alert/:oid" element={<AlertDetail />} /></Routes>,
    '/alert/ZTF26aavkpsy',
  );
}

describe('AlertDetail', () => {
  it('shows the server constellation', async () => {
    renderObjectDetail(objectRow({ constellation: 'Orion' }));
    expect(await screen.findByText('Orion')).toBeInTheDocument();
    expect(screen.getByText('Location')).toBeInTheDocument();
  });

  it('hides the card when it is null', async () => {
    renderObjectDetail(objectRow({ constellation: null }));
    await screen.findByText('Observations');
    expect(screen.queryByText('Location')).toBeNull();
  });
});

// ── Live alert detail ─────────────────────────────────────────────────────────

const ztfDetail = (extra = {}) => ({
  id: 1, external_id: '3444419073915015052', ra: 266.695, dec: -24.062,
  alert_type: 'ztf_fink', classification: 'SN candidate', survey: 'ztf_fink',
  detected_at: null, ingested_at: null, object_id: 'ZTF26aavkpsy',
  coords: { ra: 266.69, dec: -24.06, jd: 2461198.9 },
  photometry: {}, classification_scores: {}, crossmatch: {}, host: {},
  context: { constellation: 'Orion' },       // the alert's own claim: must be ignored
  ...extra,
});

function renderLiveDetail(detail) {
  getLiveAlertDetail.mockResolvedValue(detail);
  return inRouter(
    <Routes><Route path="/live-sky/:externalId" element={<LiveAlertDetail />} /></Routes>,
    '/live-sky/3444419073915015052',
  );
}

describe('LiveAlertDetail', () => {
  it("uses the server's constellation even when the alert carries its own", async () => {
    renderLiveDetail(ztfDetail({ constellation: 'Sagittarius' }));
    expect(await screen.findByText('Sagittarius')).toBeInTheDocument();
    expect(screen.queryByText('Orion')).toBeNull();
  });

  it('hides the Direction card when the server sent null, whatever the alert says', async () => {
    renderLiveDetail(ztfDetail({ constellation: null }));
    await screen.findByText('Declination');
    expect(screen.queryByText('Direction')).toBeNull();
    expect(screen.queryByText('Orion')).toBeNull();
  });

  it('shows it on a Rubin (LSST) alert too', async () => {
    renderLiveDetail({
      id: 2, external_id: '99', ra: 10, dec: -80, alert_type: 'lsst_fink', classification: 'x',
      survey: 'lsst_fink', constellation: 'Octans', detected_at: null, ingested_at: null,
      object_id: '1', coords: { ra: 10, dec: -80 }, brightness: {},
    });
    expect(await screen.findByText('Octans')).toBeInTheDocument();
  });
});

// ── Live sky list ─────────────────────────────────────────────────────────────

describe('LiveSky', () => {
  const liveRow = (extra = {}) => ({
    id: 1, external_id: '1', ra: 266.695, dec: -24.062, alert_type: 'ztf_fink',
    classification: 'SN candidate', classification_score: 0.5, detected_at: null, ...extra,
  });

  it('shows the label from the server and hides it when null', async () => {
    getLiveClassifications.mockResolvedValue({ classifications: [] });
    getLiveAlerts.mockResolvedValue({
      alerts: [liveRow({ constellation: 'Sagittarius' }), liveRow({ id: 2, external_id: '2', constellation: null })],
      total: 2,
    });
    inRouter(<LiveSky />);

    expect(await screen.findByText('Sagittarius')).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText('Direction')).toHaveLength(1));
  });
});

// ── Nothing left in the source that guesses ───────────────────────────────────

function sourceFiles(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? sourceFiles(path) : [path];
  });
}

describe('frontend source', () => {
  it('has no browser-side constellation lookup and none of its stand-in phrases', () => {
    const src = join(process.cwd(), 'src');    // vitest runs from frontend/
    // Built from pieces so this file does not contain the phrases it searches for.
    const banned = [
      ['deep', 'space'].join(' '),
      ['the northern', 'sky'].join(' '),
      ['the southern', 'sky'].join(' '),
      ['get', 'Constellation'].join(''),
    ];
    const hits = [];
    for (const file of sourceFiles(src)) {
      const text = readFileSync(file, 'utf8').toLowerCase();
      for (const phrase of banned) {
        if (text.includes(phrase.toLowerCase())) hits.push(`${file}: ${phrase}`);
      }
    }
    expect(hits).toEqual([]);
  });
});
