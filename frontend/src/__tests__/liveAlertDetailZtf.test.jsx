/**
 * The ZTF alert page, as it was before the Rubin page got its own file. The
 * snapshot was recorded from the page at 417b608. A change to it is a change to
 * the ZTF page.
 */
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import LiveAlertDetail from '../pages/LiveAlertDetail';
import { getLiveAlertDetail } from '../lib/api';

vi.mock('../lib/api', () => ({
  getLiveAlertDetail: vi.fn(), getRubinHistory: vi.fn(), rubinImageUrl: vi.fn(), rubinSkyUrl: vi.fn(),
}));
// Draws on a canvas, which jsdom does not have.
vi.mock('../components/CosmicAnimation', () => ({
  default: ({ classification }) => <div>Animation: {classification}</div>,
}));

beforeEach(() => vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-30T12:00:00Z') }));
afterEach(() => vi.useRealTimers());

// A MOCK alert with every field the page reads.
const FULL = {
  id: 1, external_id: '3444419073915015052', ra: 266.695, dec: -24.062, constellation: 'Sagittarius',
  alert_type: 'ztf_fink', survey: 'ztf_fink', classification: 'SN candidate', object_id: 'ZTF26aavkpsy',
  detected_at: '2026-12-28T10:00:00+00:00', ingested_at: '2026-12-29T10:00:00+00:00',
  coords: { ra: 266.6954, dec: -24.0619, jd: 2461198.919 },
  photometry: { magpsf: 18.29, sigmapsf: 0.107, diffmaglim: 20.5, rb: 0.98, drb: 0.4 },
  classification_scores: { snn_sn_vs_all: 0.48, snn_snia_vs_nonia: 0.75, rf_kn_vs_nonkn: 0, slsn_score: 0.01 },
  context: { firstdate: '2026-05-09 09:31:21', lapse: 29.02 },
  crossmatch: { cdsxmatch: 'Star', tns: 'AT 2026abc', vsx: null, mangrove_lum_dist: '12.34' },
  host: { classtar: 0.12, distnr: 2.34, magnr: 19.5, ndethist: 6, nmtchps: 3 },
};
const EMPTY = {
  id: 2, external_id: '3444419073915015052', ra: 10, dec: 20, alert_type: 'ztf_fink',
  classification: 'Unknown', detected_at: null, ingested_at: null,
};

it.each([['full', FULL], ['nearly empty', EMPTY]])('renders a %s alert as before', async (_, data) => {
  getLiveAlertDetail.mockResolvedValue(data);
  const { container } = render(
    <MemoryRouter initialEntries={['/live-sky/3444419073915015052']}>
      <Routes><Route path="/live-sky/:externalId" element={<LiveAlertDetail />} /></Routes>
    </MemoryRouter>,
  );
  await screen.findByText('Photometry');
  expect(container.innerHTML.replaceAll('><', '>\n<')).toMatchSnapshot();
});
