/**
 * Only ALeRCE objects have a classifier score. TNS and CHIME/FRB objects store a
 * placeholder, which no card, page or filter label may present as confidence.
 */

import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import AlertTable from '../components/AlertTable';
import AlertDetail from '../pages/AlertDetail';
import Dashboard from '../pages/Dashboard';
import { getAlertDetail, getClassifications, getRecentAlerts, getSummaryStats } from '../lib/api';

vi.mock('../lib/api', async (importActual) => ({
  ...(await importActual()),
  getAlertDetail: vi.fn(),
  getRecentAlerts: vi.fn(),
  getSummaryStats: vi.fn(),
  getClassifications: vi.fn(),
}));
vi.mock('../components/SkyMap', () => ({ default: () => null }));
vi.mock('../components/StatsBar', () => ({ default: () => null }));
vi.mock('../components/LightCurveChart', () => ({ default: () => null }));
vi.mock('../components/VisibilityCard', () => ({ default: () => null }));
vi.mock('../components/CosmicAnimation', () => ({ default: () => null }));

const FRB_STATUS = 'listed in CHIME/FRB Catalog 1';
const base = { oid: 'X1', ra: 10, dec: 20, n_detections: 1 };
const tns = {
  ...base, broker_source: 'tns', classification: 'SNIa',
  classification_probability: 1, tns_classified: true, has_real_score: false,
};
const frb = {
  ...base, broker_source: 'chimefrb', classification: 'FRB',
  classification_probability: 1, tns_classified: null, has_real_score: false,
};
const alerce = {
  ...base, broker_source: 'alerce', classification: 'SNIa',
  classification_probability: 0.72, tns_classified: null, has_real_score: true,
};

const showCard = (alert) =>
  render(<MemoryRouter><AlertTable alerts={[alert]} loading={false} /></MemoryRouter>);

const showPage = async (object) => {
  getAlertDetail.mockResolvedValue({ object, light_curve: [], probabilities: [] });
  render(
    <MemoryRouter initialEntries={['/alert/X1']}>
      <Routes><Route path="/alert/:oid" element={<AlertDetail />} /></Routes>
    </MemoryRouter>
  );
  await screen.findByText('Observations');
};

describe('Dashboard cards', () => {
  it.each([
    ['a typed TNS object', tns, 'classified'],
    [
      'an untyped TNS object',
      { ...tns, classification: null, classification_probability: 0.5, tns_classified: false },
      'not yet classified',
    ],
    ['an FRB', frb, FRB_STATUS],
  ])('show a status and no percentage for %s', (_, alert, status) => {
    showCard(alert);
    expect(screen.getByText(status)).toBeInTheDocument();
    expect(screen.queryByText(/%|confidence/i)).not.toBeInTheDocument();
  });

  it('show the score of an ALeRCE object', () => {
    showCard(alerce);
    expect(screen.getByText('72% confidence')).toBeInTheDocument();
    expect(screen.queryByText(/^(not yet )?classified$|Catalog 1/)).not.toBeInTheDocument();
  });

  it('show no percentage for a TNS object when the API does not send has_real_score', () => {
    showCard({ ...tns, has_real_score: undefined });
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });

  it('say which objects the score filter affects when nothing is found', () => {
    render(<AlertTable alerts={[]} loading={false} />);
    expect(screen.getByText(/minimum ALeRCE score, which only affects ALeRCE objects/)).toBeInTheDocument();
  });
});

describe('Object page', () => {
  it('says an FRB is listed in the catalog, with no percentage or confidence', async () => {
    await showPage(frb);
    expect(screen.getByText(FRB_STATUS)).toBeInTheDocument();
    expect(screen.queryByText(/%|confidence/i)).not.toBeInTheDocument();
  });

  it('does not call a missing score low confidence', async () => {
    await showPage({ ...alerce, classification_probability: null, has_real_score: false });
    expect(screen.getByText('N/A')).toBeInTheDocument();
    expect(screen.queryByText('Low confidence')).not.toBeInTheDocument();
  });
});

describe('Dashboard slider', () => {
  it('is labelled as a filter on ALeRCE scores', async () => {
    getRecentAlerts.mockResolvedValue({ alerts: [], total: 0 });
    getSummaryStats.mockResolvedValue({});
    getClassifications.mockResolvedValue({ classifications: [] });
    render(<MemoryRouter><Dashboard /></MemoryRouter>);

    expect(await screen.findByRole('slider', { name: 'Minimum ALeRCE score' })).toBeInTheDocument();
    expect(screen.getByText(/Min ALeRCE score:/)).toBeInTheDocument();
    expect(screen.getByTitle(/TNS and CHIME\/FRB objects have no score, so this never hides them/)).toBeInTheDocument();
    expect(screen.queryByText(/Min conf/)).not.toBeInTheDocument();
  });
});
