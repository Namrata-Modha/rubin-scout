/**
 * The object page's visibility card, including a night with no darkness, when
 * the API returns null for the dark window and the peak altitude.
 */

import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import VisibilityCard from '../VisibilityCard';
import { getObservatories, getVisibility } from '../../lib/api';

vi.mock('../../lib/api', () => ({ getObservatories: vi.fn(), getVisibility: vi.fn() }));

// jsdom has no ResizeObserver; the chart needs one to mount
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

const night = {
  hourly_altitudes: [
    { time: '2026-12-22T13:00:00+00:00', altitude: 10, sun_altitude: -15 },
    { time: '2026-12-22T14:00:00+00:00', altitude: 22, sun_altitude: -28 },
  ],
  dark_start: '2026-12-22T13:15:00+00:00',
  dark_end: '2026-12-23T00:05:00+00:00',
  moon_separation: 34.9,
  observable: true,
  max_altitude: 55.3,
  observable_hours: 6.8,
};

const open = async (data) => {
  getVisibility.mockResolvedValue(data);
  render(<VisibilityCard oid="ZTF26aavkpsy" />);
  await userEvent.click(screen.getByRole('button', { name: /Visibility Tonight/ }));
  await screen.findByText(/Peak altitude/);
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('ResizeObserver', ResizeObserverStub);
  vi.spyOn(console, 'log').mockImplementation(() => {});
  getObservatories.mockResolvedValue({
    observatories: { devasthal: { name: 'Devasthal', location: 'India', lat: 29.4, lon: 79.7 } },
  });
});

describe('VisibilityCard', () => {
  it('shows the dark window and the peak altitude in darkness', async () => {
    await open(night);
    expect(screen.getByText(/Observable tonight at Devasthal/)).toHaveTextContent('YES');
    expect(screen.getByText('55.3°')).toBeInTheDocument();
    expect(screen.getByText(/13:15 UTC – 00:05 UTC/)).toBeInTheDocument();
  });

  it('says so when the night has no darkness', async () => {
    await open({
      ...night,
      dark_start: null,
      dark_end: null,
      max_altitude: null,
      observable: false,
      observable_hours: 0,
    });
    expect(screen.getByText(/No astronomical darkness tonight at Devasthal/)).toBeInTheDocument();
    expect(screen.queryByText(/null/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Dark window/)).not.toBeInTheDocument();
  });
});
