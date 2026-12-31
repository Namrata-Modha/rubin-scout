/**
 * The Rubin alert page. The detail response is a MOCK in the real shape, with every
 * field filled in; the history is a MOCK too.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { cloneElement } from 'react';
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import RubinBrightnessChart, { BANDS, fluxAxis } from '../components/RubinBrightnessChart';
import LiveAlertDetail from '../pages/LiveAlertDetail';

// jsdom has no layout, so the chart is given a size.
vi.mock('recharts', async (original) => ({
  ...(await original()),
  ResponsiveContainer: ({ children }) => cloneElement(children, { width: 800, height: 300 }),
}));

const ID = '171405084085715059';
const OTHER = '171405142326772511';

const detail = (extra = {}) => ({
  id: 1, external_id: ID, ra: 53.67592, dec: -31.88111, constellation: 'Fornax',
  alert_type: 'lsst_fink', survey: 'lsst_fink', classification: 'in_tns',
  detected_at: '2026-12-29T02:45:14+00:00', ingested_at: '2026-12-29T03:30:00+00:00',
  object_id: '171141216510410769',
  coords: { ra: 53.67592, dec: -31.88111, jd: 2461403.61475, mjd: 61403.11475 },
  brightness: {
    flux_njy: 18107.24, flux_err_njy: 186.34, band: 'i (near-infrared)', snr: 96.21,
    snr_explanation: 'Far above random noise.', magnitude: 20.7553, trend: 'brightening',
    explanation: 'Brighter than the reference image. Magnitude runs backwards.',
  },
  quality: { reliability: 0.9987, reliability_version: '0.3', hint: 'Not given a verdict label.' },
  classifier_scores: [
    { key: 'cats', label: 'CATS classifier confidence', hint: 'The CATS hint.', value: 0.9987 },
    { key: 'snn_sn_vs_others', label: 'SuperNNova: supernova vs other', hint: 'The SNN hint.', value: 0.02 },
    { key: 'early_snia', label: 'Early Type Ia', hint: 'The Ia hint.', value: 0.31 },
  ],
  crossmatch: [
    { key: 'tns_name', label: 'TNS name', value: 'AT 2026afmb' },
    { key: 'gaia_parallax', label: 'Gaia parallax', value: '0.5 mas' },
  ],
  ...extra,
});

const point = (id, band, time, flux_ujy) => ({ id, band, time, flux_ujy, flux_err_ujy: 0.2 });
const history = (extra = {}) => ({
  object_id: '171141216510410769', total_sightings: 5, first_seen: '2026-10-30T03:15:01Z',
  points: [point('1', 'r', '2026-11-12T06:00:00Z', 17), point('2', 'r', '2026-12-29T03:00:00Z', 11)],
  not_comparable: 3, unusable: 0,
  trends: [{ band: 'r', direction: 'fading', percent_change: -35.3, first_night: '2026-11-11', last_night: '2026-12-28' }],
  ...extra,
});

let answers;     // path ending -> body, or an Error / a promise
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-30T12:00:00Z') });
  answers = { [ID]: detail(), [`${ID}/history`]: history() };
  vi.stubGlobal('fetch', vi.fn(async (url) => {
    const answer = await answers[url.split('/live-alerts/live/')[1]];
    if (answer === undefined) return { ok: false, status: 502, statusText: 'Bad Gateway' };
    // Text, as it crosses the network, so that JSON.parse really runs.
    return { ok: true, json: async () => JSON.parse(typeof answer === 'string' ? answer : JSON.stringify(answer)) };
  }));
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const open = (id = ID) => render(
  <MemoryRouter initialEntries={[`/live-sky/${id}`]}>
    <Link to={`/live-sky/${OTHER}`}>next alert</Link>
    <Routes><Route path="/live-sky/:externalId" element={<LiveAlertDetail />} /></Routes>
  </MemoryRouter>,
);
const images = () => Object.fromEntries(
  screen.getAllByRole('img').map((img) => [img.getAttribute('src').split('/').at(-1), img]),
);

describe('the page', () => {
  it('shows its sections in order, closed details last', async () => {
    open();
    await screen.findByRole('heading', { name: 'Fading since November' });
    expect(screen.getAllByRole('heading').filter((h) => h.tagName !== 'H3').map((h) => h.textContent)).toEqual([
      'AT 2026afmb', 'How Rubin spotted it', 'Fading since November', 'What the software thinks', 'To put it in scale',
    ]);
    expect(document.querySelector('details').open).toBe(false);
    expect(screen.getByText(/Showing 2 of 5 sightings\./)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /See it on Fink/ })).toHaveAttribute('href', 'https://lsst.fink-portal.org/171141216510410769');
    expect(screen.getByRole('link', { name: /See it on TNS/ })).toHaveAttribute('href', 'https://www.wis-tns.org/object/2026afmb');
    expect(screen.getByText('Detected 1 day ago')).toBeInTheDocument();
    expect(screen.getByText('Ingested 1 day ago')).toBeInTheDocument();
    expect(document.body.textContent).toContain('Star field from the Digitized Sky Survey, STScI/NASA, coloured by CDS.');
  });

  it('has the three images in order, sharp pixels, and alt text on all four', async () => {
    open();
    await screen.findByText('New photo');
    expect(Object.keys(images())).toEqual(['sky', 'science', 'template', 'difference']);
    for (const img of screen.getAllByRole('img')) expect(img.alt).not.toBe('');
    expect(images().difference).toHaveStyle({ imageRendering: 'pixelated' });
  });

  it("works out the size from the loaded image's width", async () => {
    open();
    await screen.findByText('New photo');
    Object.defineProperty(images().science, 'naturalWidth', { value: 50 });
    fireEvent.load(images().science);
    expect(screen.getByText(/about 10 arcseconds/)).toBeInTheDocument();
  });

  it('shows the class name and no TNS link without a TNS name', async () => {
    answers[ID] = detail({ classification: 'most_likely_sn', crossmatch: undefined });
    open();
    expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent('Likely Supernova');
    expect(screen.queryByRole('link', { name: /TNS/ })).toBeNull();
  });

  it('never rounds a score to certainty, on the page or in its details', async () => {
    answers[ID] = detail({ classifier_scores: [
      { key: 'cats', label: 'CATS classifier confidence', value: 0.9999963 },
      { key: 'early_snia', label: 'Early Type Ia', value: 0.0002 },
    ] });
    open();
    await screen.findByRole('heading', { name: 'What the software thinks' });
    expect(screen.getAllByText('over 99.9%')).toHaveLength(2);
    expect(screen.getAllByText('under 0.1%')).toHaveLength(2);
    expect(document.body.textContent).not.toMatch(/100\.0%|\b0\.0%/);
  });

  it.each([[0.99997, 'over 0.999'], [0.0001, 'under 0.001'], [1, '1.000'], [0, '0.000']])(
    'shows a reliability of %f as %s in the details', async (reliability, text) => {
      answers[ID] = detail({ quality: { reliability, reliability_version: '0.3' } });
      open();
      const label = await screen.findByText('Reliability');
      expect(label.parentElement).toHaveTextContent(`Reliability${text}`);
    },
  );

  it('writes a sentence instead of a chart for one sighting', async () => {
    answers[`${ID}/history`] = history({ total_sightings: 1, points: [history().points[1]], not_comparable: 0, trends: [] });
    open();
    expect(await screen.findByText(/seen this once so far/)).toBeInTheDocument();
    expect(document.querySelector('.recharts-surface')).toBeNull();
  });

  it('opens the details with the keyboard target every browser gives a summary', async () => {
    open();
    const summary = await screen.findByText('All the technical details');
    expect(summary.tagName).toBe('SUMMARY');
    expect(summary.parentElement.tagName).toBe('DETAILS');
  });
});

describe('nothing the old page showed is gone', () => {
  // What the page at 417b608 showed for such an alert, tooltips included. Compared
  // with that page's own output on three real alerts on 2026-12-30: only labels
  // were reworded, such as "those bars are absent" to "those scores are absent".
  // The noise sentence was reworded later: it claimed "a real change".
  const OLD_TEXT = [
    'Known TNS Counterpart', '🏷️', 'Already listed in TNS when the alert was sent (Fink/LSST)',
    'The IAU Transient Name Server (TNS) already listed a counterpart for this alert',
    'Rubin / LSST', "processed through Fink's separate LSST deployment", 'Rubin object', '171141216510410769', ID, 'Detected', 'Ingested', '1 day ago',
    'Direction', 'Fornax', '53.6759°', 'Declination', '-31.8811°', 'South is negative',
    'Observed (MJD)', '61403.1148', 'JD', '2461403.615', 'Filter band', 'i (near-infrared)', 'Which filter caught it',
    'Magnitude (AB)', '20.76', 'lower', 'Difference flux', '18107.2 nJy', '± 186.3 nJy',
    'Signal-to-noise', '96.2σ', 'How far above the noise',
    'Brighter than the reference image. Magnitude runs backwards.', 'Far above random noise.',
    'Detection quality', 'Reliability', 'v0.3', '0.999', 'Not given a verdict label.',
    'Fink LSST classifiers', 'Only the classifiers Fink ran on this alert are shown.',
    'CATS classifier confidence', 'The CATS hint.', '99.9%', 'SuperNNova: supernova vs other', 'The SNN hint.', '2.0%',
    'Early Type Ia', 'The Ia hint.', '31.0%',
    'Catalog cross-match', 'TNS name', 'AT 2026afmb', 'Gaia parallax', '0.5 mas',
    'Möller et al. 2021, MNRAS 501, 3272', 'Vera C. Rubin Observatory (LSST) alert stream.',
    "Classifications by Fink's CATS and SuperNNova models.", 'diaSourceId',
  ];

  it('keeps every value', async () => {
    open();
    await screen.findByText('All the technical details');
    const text = document.body.textContent;
    expect(OLD_TEXT.filter((old) => !text.includes(old))).toEqual([]);
  });

  it('keeps the values of a negative alert, and says fainter instead of fading', async () => {
    answers[ID] = detail({ brightness: {
      flux_njy: -31113.02, flux_err_njy: 287.8, snr: 108.1, magnitude: null, trend: 'fading',
      explanation: 'Fading: currently dimmer than the reference image.',
    } });
    answers[`${ID}/history`] = undefined;
    open();
    await screen.findByText("couldn't be loaded", { exact: false });
    const text = document.body.textContent;
    for (const kept of ['Change vs. reference', '-31113.0 nJy', '± 287.8 nJy', '108.1σ', 'a negative difference has no magnitude']) {
      expect(text).toContain(kept);
    }
    expect(text).not.toMatch(/fading|extra light/i);
    expect(screen.getByText('What changed')).toBeInTheDocument();
  });
});

describe('when something does not load', () => {
  it('shows the page before the images and the history', async () => {
    answers[`${ID}/history`] = new Promise(() => {});
    open();
    expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent('AT 2026afmb');
    expect(screen.getByText(/Loading the brightness history/)).toBeInTheDocument();
    expect(screen.queryByText(/Rubin has seen it/)).toBeNull();
  });

  it('says the history could not be loaded, never that there is none', async () => {
    answers[`${ID}/history`] = undefined;
    open();
    expect(await screen.findByText("The brightness history couldn't be loaded right now.")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/no sightings|nothing to plot/i);
  });

  it('becomes one column without the sky image, and stops mentioning the circle', async () => {
    open();
    await screen.findByText('New photo');
    expect(screen.getByTestId('hero').className).toContain('grid');
    fireEvent.error(images().sky);
    expect(screen.getByTestId('hero').className).not.toContain('grid');
    expect(document.body.textContent).not.toMatch(/circle/);
  });

  it('marks one failed image, and hides the section when all three fail', async () => {
    open();
    await screen.findByText('New photo');
    fireEvent.error(images().template);
    expect(screen.getByText('Not available')).toBeInTheDocument();
    expect(Object.keys(images())).toEqual(['sky', 'science', 'difference']);
    fireEvent.error(images().science);
    fireEvent.error(images().difference);
    expect(screen.queryByText('How Rubin spotted it')).toBeNull();
    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument();
  });
});

describe('moving to another alert', () => {
  it('drops the images, chart and late answers of the previous one', async () => {
    let answerLate;
    answers[`${ID}/history`] = new Promise((resolve) => { answerLate = resolve; });
    answers[OTHER] = detail({ external_id: OTHER, crossmatch: [{ key: 'tns_name', label: 'TNS name', value: 'AT 2026aniv' }] });
    answers[`${OTHER}/history`] = new Promise(() => {});
    open();
    await screen.findByRole('heading', { name: 'AT 2026afmb' });
    fireEvent.error(images().sky);

    await userEvent.setup({ delay: null }).click(screen.getByText('next alert'));
    expect(screen.queryByText('AT 2026afmb')).toBeNull();
    await screen.findByRole('heading', { name: 'AT 2026aniv' });
    await act(async () => answerLate(history()));

    for (const img of screen.getAllByRole('img')) expect(img.getAttribute('src')).toContain(OTHER);
    expect(images().sky).toBeInTheDocument();         // the failure was the other alert's
    expect(screen.queryByText('Fading since November')).toBeNull();
    expect(screen.getByText(/Loading the brightness history/)).toBeInTheDocument();
  });

  it('ignores a detail answer that arrives after leaving', async () => {
    let answerLate;
    answers[ID] = new Promise((resolve) => { answerLate = resolve; });
    answers[OTHER] = detail({ external_id: OTHER, crossmatch: [{ key: 'tns_name', label: 'TNS name', value: 'AT 2026aniv' }] });
    open();
    await userEvent.setup({ delay: null }).click(screen.getByText('next alert'));
    await screen.findByRole('heading', { name: 'AT 2026aniv' });
    await act(async () => answerLate(detail()));
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('AT 2026aniv');
  });
});

it('an 18-digit ID survives JavaScript as a string and not as a number', async () => {
  expect(String(JSON.parse(`{"id":${ID}}`).id)).not.toBe(ID);
  const { getRubinHistory } = await import('../lib/api');
  answers[`${ID}/history`] = JSON.stringify(history({ points: [point(ID, 'r', '2026-12-29T03:00:00Z', 1)] }));
  expect((await getRubinHistory(ID)).points[0].id).toBe(ID);
});

describe('the chart', () => {
  const all = Object.keys(BANDS).flatMap((band, i) => [
    point(`${band}1`, band, '2026-11-12T06:00:00Z', 10 + i), point(`${band}2`, band, '2026-12-12T06:00:00Z', 5 + i),
  ]);

  it('gives each of the six filters its own colour and its own shape', () => {
    const { container } = render(<RubinBrightnessChart points={all} summary="In words." />);
    const markers = [...container.querySelectorAll('.recharts-scatter path[data-band]')];
    expect(markers).toHaveLength(12);
    expect(new Set(markers.map((m) => m.dataset.shape)).size).toBe(6);
    expect(new Set(markers.map((m) => m.getAttribute('fill'))).size).toBe(6);
    expect(container.querySelectorAll('.recharts-errorBar').length).toBe(12);
    expect(screen.getByText('In words.')).toHaveClass('sr-only');
    expect(screen.getAllByText('y (infrared)').length).toBeGreaterThan(0);
  });

  it('includes zero and draws its line only when a value is negative', () => {
    const negative = [point('1', 'r', '2026-11-12T06:00:00Z', -20), point('2', 'r', '2026-12-12T06:00:00Z', -30)];
    const { container, rerender } = render(<RubinBrightnessChart points={negative} summary="" />);
    expect(container.querySelector('.recharts-reference-line')).not.toBeNull();
    const axis = fluxAxis(negative);
    expect(axis.ticks).toContain(0);
    expect(axis.min).toBeLessThanOrEqual(-30.2);
    rerender(<RubinBrightnessChart points={all} summary="" />);
    expect(container.querySelector('.recharts-reference-line')).toBeNull();
  });

  it('keeps every value and its error inside the axis', () => {
    for (const values of [[0.001, 0.0012], [45, 46], [-5, 7], [1000, 90000]]) {
      const points = values.map((v, i) => point(String(i), 'r', `2026-12-1${i}T00:00:00Z`, v));
      const { min, max, ticks } = fluxAxis(points);
      expect(min).toBeLessThanOrEqual(Math.min(...values) - 0.2);
      expect(max).toBeGreaterThanOrEqual(Math.max(...values) + 0.2);
      expect(ticks.length).toBeLessThanOrEqual(8);
    }
  });
});
