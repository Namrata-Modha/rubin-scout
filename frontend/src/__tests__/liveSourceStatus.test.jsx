/**
 * Live Sky shows, per source, when the last alert was received, fetched in its
 * own request so the alert list still works if the status request fails.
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

const status = (rubin, ztf) => ({
  sources: [
    { source: 'fink_lsst', last_ingested_at: rubin, alerts_last_24h: rubin ? 3 : 0 },
    { source: 'fink_ztf', last_ingested_at: ztf, alerts_last_24h: ztf ? 9 : 0 },
  ],
});

const renderPage = () =>
  render(
    <MemoryRouter>
      <LiveSky />
    </MemoryRouter>,
  );

beforeEach(() => {
  vi.clearAllMocks();
  // Only Date is faked; promises and timers stay real so async rendering works.
  vi.useFakeTimers({ toFake: ['Date'] });
  getLiveAlerts.mockResolvedValue({ alerts: [alertRow], total: 1 });
  getLiveClassifications.mockResolvedValue({ classifications: [] });
});

afterEach(() => vi.useRealTimers());

describe('Live Sky source status', () => {
  it('shows a UTC line for Rubin and for ZTF, with no quiet note inside 12 hours', async () => {
    vi.setSystemTime(new Date('2026-12-17T18:39:00Z'));
    getLiveStatus.mockResolvedValue(status('2026-12-17T07:39:00+00:00', '2026-12-17T10:02:00+00:00'));
    renderPage();

    expect(
      await screen.findByText('Last Rubin / LSST alert received: Dec 17, 07:39 UTC (11 hours ago)'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Last ZTF alert received: Dec 17, 10:02 UTC (8 hours ago)'),
    ).toBeInTheDocument();
    expect(screen.queryByText(QUIET_NOTE, { exact: false })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: "Rubin's own status page" })).not.toBeInTheDocument();
  });

  it('adds the quiet note and a new-tab link once Rubin is more than 12 hours quiet', async () => {
    vi.setSystemTime(new Date('2026-12-18T00:00:00Z'));
    getLiveStatus.mockResolvedValue(status('2026-12-17T07:39:00+00:00', '2026-12-17T10:02:00+00:00'));
    renderPage();

    expect(await screen.findByText(QUIET_NOTE, { exact: false })).toBeInTheDocument();
    const link = screen.getByRole('link', { name: "Rubin's own status page" });
    expect(link).toHaveAttribute('href', STATUS_URL);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('does not add the note at exactly 12 hours, and does just after', async () => {
    vi.setSystemTime(new Date('2026-12-17T19:39:00Z'));
    getLiveStatus.mockResolvedValue(status('2026-12-17T07:39:00+00:00', '2026-12-17T10:02:00+00:00'));
    const { unmount } = renderPage();
    await screen.findByText(/Last Rubin \/ LSST alert received/);
    expect(screen.queryByText(QUIET_NOTE, { exact: false })).not.toBeInTheDocument();
    unmount();

    vi.setSystemTime(new Date('2026-12-17T19:40:00Z'));
    renderPage();
    expect(await screen.findByText(QUIET_NOTE, { exact: false })).toBeInTheDocument();
  });

  it('says so when a source has no alerts at all', async () => {
    vi.setSystemTime(new Date('2026-12-17T18:39:00Z'));
    getLiveStatus.mockResolvedValue(status(null, '2026-12-17T10:02:00+00:00'));
    renderPage();

    expect(await screen.findByText('No Rubin / LSST alerts received yet')).toBeInTheDocument();
    expect(screen.getByText(/Last ZTF alert received/)).toBeInTheDocument();
    expect(screen.queryByText(QUIET_NOTE, { exact: false })).not.toBeInTheDocument();
  });

  it('shows nothing extra and no error, and still lists alerts, when the status request fails', async () => {
    vi.setSystemTime(new Date('2026-12-18T00:00:00Z'));
    getLiveStatus.mockRejectedValue(new Error('API error: 500 Internal Server Error'));
    renderPage();

    expect(await screen.findByText('LIST-ROW-1')).toBeInTheDocument();
    await waitFor(() => expect(getLiveStatus).toHaveBeenCalled());
    expect(screen.queryByText(/alert received|alerts received yet/)).not.toBeInTheDocument();
    expect(screen.queryByText(QUIET_NOTE, { exact: false })).not.toBeInTheDocument();
    expect(screen.queryByText(/Failed to load/)).not.toBeInTheDocument();
    expect(screen.queryByText(/API error/)).not.toBeInTheDocument();
  });
});
