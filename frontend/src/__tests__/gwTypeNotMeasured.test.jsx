/**
 * An event with no mass measurement is stored with an empty classification.
 * The GW page must say "Type not measured" for it: no guessed type, no
 * percentage and no probability bar. Events with a classification are
 * unchanged.
 */

import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import GravitationalWaves from '../pages/GravitationalWaves';
import { getGWEvents } from '../lib/api';

vi.mock('../lib/api', () => ({
  getGWEvents: vi.fn(),
  seedGWEvents: vi.fn(),
  crossMatchGWEvent: vi.fn(),
}));

const base = {
  significance: 'confident',
  description: 'A test event',
  event_time: '2025-01-01T00:00:00Z',
  n_candidates: 0,
};

const unmeasured = {
  ...base,
  superevent_id: 'GW250101_000000',
  type: 'Type not measured',
  type_key: 'Unknown',
  classification: {},
};

const measured = {
  ...base,
  superevent_id: 'GW250102_000000',
  type: 'Binary Black Hole',
  type_key: 'BBH',
  classification: { BBH: 1.0 },
};

const renderPage = () =>
  render(
    <MemoryRouter>
      <GravitationalWaves />
    </MemoryRouter>,
  );

beforeEach(() => {
  vi.clearAllMocks();
});

describe('GW event with an empty classification', () => {
  it('shows "Type not measured" and never a guessed type', async () => {
    getGWEvents.mockResolvedValue({ events: [unmeasured], total: 1 });
    renderPage();

    expect(await screen.findByText('GW250101_000000')).toBeInTheDocument();
    expect(screen.getByText('Type not measured')).toBeInTheDocument();
    expect(screen.queryByText('Black Holes Merging')).not.toBeInTheDocument();
    expect(screen.queryByText('Neutron Stars Colliding')).not.toBeInTheDocument();
  });

  it('shows no percentage and no probability bar', async () => {
    getGWEvents.mockResolvedValue({ events: [unmeasured], total: 1 });
    const { container } = renderPage();

    await screen.findByText('GW250101_000000');
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
    expect(screen.queryByText(/probab/i)).not.toBeInTheDocument();
    expect(container.querySelector('[role="progressbar"], progress, meter')).toBeNull();
  });

  it('treats a missing mass measurement the same when type_key alone says Unknown', async () => {
    const { classification, ...noClassificationField } = unmeasured; // eslint-disable-line no-unused-vars
    getGWEvents.mockResolvedValue({ events: [noClassificationField], total: 1 });
    renderPage();

    expect(await screen.findByText('Type not measured')).toBeInTheDocument();
  });

  it('leaves an event that has a classification unchanged', async () => {
    getGWEvents.mockResolvedValue({ events: [unmeasured, measured], total: 2 });
    renderPage();

    expect(await screen.findByText('GW250102_000000')).toBeInTheDocument();
    expect(screen.getByText('Black Holes Merging')).toBeInTheDocument();
    expect(screen.getAllByText('Type not measured')).toHaveLength(1);
  });
});
