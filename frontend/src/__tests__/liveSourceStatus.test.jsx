/**
 * Live Sky shows, per source, when the last alert was received and when the
 * feed was last checked, fetched in its own request so the alert list still
 * works if the status request fails.
 */

import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import LiveSky from '../pages/LiveSky';
import { getLiveAlerts, getLiveClassifications, getLiveStatus } from '../lib/api';

vi.mock('../lib/api', () => ({
  getLiveAlerts: vi.fn(),
  getLiveClassifications: vi.fn(),
  getLiveStatus: vi.fn(),
}));
vi.mock('../components/SkyMap', () => ({ default: () => null }));

const STATUS_URL = 'https://ls.st/alert-stream-status';
// The note and link this page used to show; neither may appear any more.
const OLD_NOTE = 'quiet stretches are normal';
const CURATED_NOTE =
  "Rubin Scout shows a small, curated selection of Rubin's alerts, picked through the Fink broker, not the full stream.";
const STALE_WARNING =
  'Rubin Scout has not been able to check this feed recently, so the information above may be out of date.';

const alertRow = {
  id: 1,
  external_id: 'LIST-ROW-1',
  ra: 10,
  dec: 20,
  alert_type: 'ztf_fink',
  classification: 'SN candidate',
  classification_score: 0.5,
  detected_at: '2026-12-17T08:00:00+00:00',
  ingested_at: '2026-12-17T08:05:00+00:00',
};

const status = ({ rubin = null, rubinChecked = null, ztf = null, ztfChecked = null } = {}) => ({
  sources: [
    { source: 'fink_lsst', last_ingested_at: rubin, last_checked_at: rubinChecked, alerts_last_24h: rubin ? 3 : 0 },
    { source: 'fink_ztf', last_ingested_at: ztf, last_checked_at: ztfChecked, alerts_last_24h: ztf ? 9 : 0 },
  ],
});

const renderPage = () =>
  render(
    <MemoryRouter>
      <LiveSky />
    </MemoryRouter>,
  );

const curatedText = () => screen.queryByText(CURATED_NOTE, { exact: false });
const expectNoOldNote = () => {
  expect(screen.queryByText(OLD_NOTE, { exact: false })).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: /status page/i })).not.toBeInTheDocument();
  expect(document.querySelector(`a[href*="${STATUS_URL}"]`)).toBeNull();
};
const warningText = () => screen.queryByText(STALE_WARNING, { exact: false });

beforeEach(() => {
  vi.clearAllMocks();
  // Only Date is faked; promises and timers stay real so async rendering works.
  vi.useFakeTimers({ toFake: ['Date'] });
  getLiveAlerts.mockResolvedValue({ alerts: [alertRow], total: 1 });
  getLiveClassifications.mockResolvedValue({ classifications: [] });
});

afterEach(() => vi.useRealTimers());

describe('Live Sky source status lines', () => {
  it('shows a UTC alert line and a checked line for Rubin and for ZTF, with neither note when fresh', async () => {
    vi.setSystemTime(new Date('2026-12-17T18:39:00Z'));
    getLiveStatus.mockResolvedValue(
      status({
        rubin: '2026-12-17T07:39:00+00:00',
        rubinChecked: '2026-12-17T18:30:00+00:00',
        ztf: '2026-12-17T10:02:00+00:00',
        ztfChecked: '2026-12-17T10:05:00+00:00',
      }),
    );
    renderPage();

    expect(
      await screen.findByText('Last Rubin / LSST alert received: Dec 17, 07:39 UTC (11 hours ago)'),
    ).toBeInTheDocument();
    expect(screen.getByText('Last checked: Dec 17, 18:30 UTC (9 minutes ago)')).toBeInTheDocument();
    expect(screen.getByText('Last ZTF alert received: Dec 17, 10:02 UTC (8 hours ago)')).toBeInTheDocument();
    expect(screen.getByText('Last checked: Dec 17, 10:05 UTC (8 hours ago)')).toBeInTheDocument();
    expect(curatedText()).toBeInTheDocument();
    expectNoOldNote();
    expect(warningText()).not.toBeInTheDocument();
  });

  it('uses singular units and says Never checked when there is no completed check', async () => {
    vi.setSystemTime(new Date('2026-12-17T08:39:00Z'));
    getLiveStatus.mockResolvedValue(
      status({
        rubin: '2026-12-17T07:39:00+00:00',
        rubinChecked: '2026-12-17T08:38:00+00:00',
        ztf: '2026-12-17T08:09:00+00:00',
        ztfChecked: null,
      }),
    );
    renderPage();

    expect(
      await screen.findByText('Last Rubin / LSST alert received: Dec 17, 07:39 UTC (1 hour ago)'),
    ).toBeInTheDocument();
    expect(screen.getByText('Last checked: Dec 17, 08:38 UTC (1 minute ago)')).toBeInTheDocument();
    expect(screen.getByText('Never checked')).toBeInTheDocument();
  });

  it('says so when a source has no alerts at all', async () => {
    vi.setSystemTime(new Date('2026-12-17T18:39:00Z'));
    getLiveStatus.mockResolvedValue(status({ rubin: null, ztf: '2026-12-17T10:02:00+00:00' }));
    renderPage();

    expect(await screen.findByText('No Rubin / LSST alerts received yet')).toBeInTheDocument();
    expect(screen.getByText(/Last ZTF alert received/)).toBeInTheDocument();
    expect(curatedText()).toBeInTheDocument();
    expectNoOldNote();
    // Rubin was never checked in this fixture, so the stale warning applies.
    expect(warningText()).toBeInTheDocument();
  });
});

describe('Live Sky curated note and stale-check warning', () => {
  const NOW = '2026-12-18T00:00:00Z';
  const RECENT = '2026-12-17T23:45:00+00:00'; // 15 minutes before NOW
  const AT_60 = '2026-12-17T23:00:00+00:00'; // exactly 60 minutes before NOW
  const AT_61 = '2026-12-17T22:59:00+00:00'; // 61 minutes before NOW
  // Rubin's last alert: quiet (over 12 hours), fresh (under 12 hours), or none.
  const alertAges = [
    ['quiet', '2026-12-17T07:39:00+00:00'],
    ['fresh', '2026-12-17T23:30:00+00:00'],
    ['missing', null],
  ];

  it.each(alertAges)(
    'shows the curated sentence and never the old note or link (%s Rubin alert)',
    async (_name, rubin) => {
      vi.setSystemTime(new Date(NOW));
      getLiveStatus.mockResolvedValue(status({ rubin, rubinChecked: RECENT }));
      renderPage();

      expect(await screen.findByText(CURATED_NOTE, { exact: false })).toBeInTheDocument();
      expectNoOldNote();
      expect(warningText()).not.toBeInTheDocument();
    },
  );

  it.each(alertAges)(
    'warns when the Rubin check is 61 minutes old (%s Rubin alert)',
    async (_name, rubin) => {
      vi.setSystemTime(new Date(NOW));
      getLiveStatus.mockResolvedValue(status({ rubin, rubinChecked: AT_61 }));
      renderPage();

      expect(await screen.findByText(STALE_WARNING, { exact: false })).toBeInTheDocument();
      expect(curatedText()).toBeInTheDocument();
      expectNoOldNote();
    },
  );

  it.each(alertAges)(
    'warns when Rubin was never checked (%s Rubin alert)',
    async (_name, rubin) => {
      vi.setSystemTime(new Date(NOW));
      getLiveStatus.mockResolvedValue(status({ rubin, rubinChecked: null }));
      renderPage();

      expect(await screen.findByText(STALE_WARNING, { exact: false })).toBeInTheDocument();
      expect(screen.getAllByText('Never checked').length).toBeGreaterThanOrEqual(1);
      expectNoOldNote();
    },
  );

  it.each(alertAges)(
    'does not warn at exactly 60 minutes (%s Rubin alert)',
    async (_name, rubin) => {
      vi.setSystemTime(new Date(NOW));
      getLiveStatus.mockResolvedValue(status({ rubin, rubinChecked: AT_60 }));
      renderPage();

      expect(await screen.findByText(CURATED_NOTE, { exact: false })).toBeInTheDocument();
      expect(warningText()).not.toBeInTheDocument();
    },
  );

  it('the staleness rule is Rubin only: a stale or missing ZTF check gets no warning', async () => {
    vi.setSystemTime(new Date(NOW));
    getLiveStatus.mockResolvedValue(
      status({
        rubin: '2026-12-17T23:30:00+00:00',
        rubinChecked: RECENT,
        ztf: '2026-12-15T10:02:00+00:00',
        ztfChecked: '2026-12-15T10:05:00+00:00',
      }),
    );
    const { unmount } = renderPage();

    expect(await screen.findByText('Last checked: Dec 15, 10:05 UTC (2 days ago)')).toBeInTheDocument();
    expect(warningText()).not.toBeInTheDocument();
    unmount();

    getLiveStatus.mockResolvedValue(
      status({ rubin: '2026-12-17T23:30:00+00:00', rubinChecked: RECENT, ztf: null, ztfChecked: null }),
    );
    renderPage();
    expect(await screen.findByText('Never checked')).toBeInTheDocument();
    expect(warningText()).not.toBeInTheDocument();
  });
});

describe('Live Sky when the status request fails', () => {
  it('shows nothing extra and no error, and still lists alerts', async () => {
    vi.setSystemTime(new Date('2026-12-18T00:00:00Z'));
    getLiveStatus.mockRejectedValue(new Error('API error: 500 Internal Server Error'));
    renderPage();

    expect(await screen.findByText('LIST-ROW-1')).toBeInTheDocument();
    await waitFor(() => expect(getLiveStatus).toHaveBeenCalled());
    expect(screen.queryByText(/alert received|alerts received yet|Last checked|Never checked/)).not.toBeInTheDocument();
    expect(curatedText()).not.toBeInTheDocument();
    expectNoOldNote();
    expect(warningText()).not.toBeInTheDocument();
    expect(screen.queryByText(/Failed to load/)).not.toBeInTheDocument();
    expect(screen.queryByText(/API error/)).not.toBeInTheDocument();
  });
});
