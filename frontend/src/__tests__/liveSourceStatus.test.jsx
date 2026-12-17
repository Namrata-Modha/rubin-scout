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
const QUIET_NOTE = 'Rubin sends alerts only while it is observing, so quiet stretches are normal.';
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

const noteText = () => screen.queryByText(QUIET_NOTE, { exact: false });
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
    expect(noteText()).not.toBeInTheDocument();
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
    expect(noteText()).not.toBeInTheDocument();
    expect(warningText()).not.toBeInTheDocument();
  });
});

describe('Live Sky quiet-stretch note', () => {
  const quiet = '2026-12-17T07:39:00+00:00'; // more than 12 hours before the mocked now below

  it('quiet and checked recently: shows the normal note and a new-tab link, not the warning', async () => {
    vi.setSystemTime(new Date('2026-12-18T00:00:00Z'));
    getLiveStatus.mockResolvedValue(status({ rubin: quiet, rubinChecked: '2026-12-17T23:45:00+00:00' }));
    renderPage();

    expect(await screen.findByText(QUIET_NOTE, { exact: false })).toBeInTheDocument();
    const link = screen.getByRole('link', { name: "Rubin's own status page" });
    expect(link).toHaveAttribute('href', STATUS_URL);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(warningText()).not.toBeInTheDocument();
  });

  it('quiet and checked exactly 60 minutes ago still counts as recent', async () => {
    vi.setSystemTime(new Date('2026-12-18T00:00:00Z'));
    getLiveStatus.mockResolvedValue(status({ rubin: quiet, rubinChecked: '2026-12-17T23:00:00+00:00' }));
    renderPage();

    expect(await screen.findByText(QUIET_NOTE, { exact: false })).toBeInTheDocument();
    expect(warningText()).not.toBeInTheDocument();
  });

  it('quiet and checked 61 minutes ago: shows the warning, not the note or the link', async () => {
    vi.setSystemTime(new Date('2026-12-18T00:00:00Z'));
    getLiveStatus.mockResolvedValue(status({ rubin: quiet, rubinChecked: '2026-12-17T22:59:00+00:00' }));
    renderPage();

    expect(await screen.findByText(STALE_WARNING, { exact: false })).toBeInTheDocument();
    expect(noteText()).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: "Rubin's own status page" })).not.toBeInTheDocument();
  });

  it('quiet and never checked: shows the warning, not the note', async () => {
    vi.setSystemTime(new Date('2026-12-18T00:00:00Z'));
    getLiveStatus.mockResolvedValue(status({ rubin: quiet, rubinChecked: null }));
    renderPage();

    expect(await screen.findByText(STALE_WARNING, { exact: false })).toBeInTheDocument();
    // Rubin and ZTF both have no completed check in this fixture.
    expect(screen.getAllByText('Never checked')).toHaveLength(2);
    expect(noteText()).not.toBeInTheDocument();
  });

  it('a fresh Rubin alert shows neither the note nor the warning, even when never checked', async () => {
    vi.setSystemTime(new Date('2026-12-17T18:39:00Z'));
    getLiveStatus.mockResolvedValue(status({ rubin: quiet, rubinChecked: null }));
    renderPage();

    await screen.findByText(/Last Rubin \/ LSST alert received/);
    expect(noteText()).not.toBeInTheDocument();
    expect(warningText()).not.toBeInTheDocument();
  });

  it('the staleness rule is Rubin only: a stale ZTF check shows its line and no warning', async () => {
    vi.setSystemTime(new Date('2026-12-17T18:39:00Z'));
    getLiveStatus.mockResolvedValue(
      status({
        rubin: '2026-12-17T18:00:00+00:00',
        rubinChecked: '2026-12-17T18:30:00+00:00',
        ztf: '2026-12-15T10:02:00+00:00',
        ztfChecked: '2026-12-15T10:05:00+00:00',
      }),
    );
    renderPage();

    expect(await screen.findByText('Last checked: Dec 15, 10:05 UTC (2 days ago)')).toBeInTheDocument();
    expect(warningText()).not.toBeInTheDocument();
    expect(noteText()).not.toBeInTheDocument();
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
    expect(noteText()).not.toBeInTheDocument();
    expect(warningText()).not.toBeInTheDocument();
    expect(screen.queryByText(/Failed to load/)).not.toBeInTheDocument();
    expect(screen.queryByText(/API error/)).not.toBeInTheDocument();
  });
});
