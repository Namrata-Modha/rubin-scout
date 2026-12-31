/** Every sentence the Rubin alert page writes. The alerts here are MOCKS. */
import { describe, expect, it } from 'vitest';
import { reliabilityText, rubinWording, scorePercent } from '../lib/rubinWording';

const NOW = new Date('2026-12-30T12:00:00Z');

const alertWith = ({ flux = 18107.24, name = 'AT 2026afmb', type, ...rest } = {}) => ({
  alert_type: 'lsst_fink', classification: 'most_likely_sn', constellation: 'Fornax',
  object_id: '171141216510410769', detected_at: '2026-12-29T02:45:14+00:00',
  brightness: {
    flux_njy: flux, snr: 96.2, snr_explanation: 'From the backend.',
    magnitude: flux > 0 ? 20.7553 : null, explanation: 'Brighter than the reference image.',
  },
  crossmatch: [
    name && { key: 'tns_name', label: 'TNS name', value: name },
    type && { key: 'tns_type', label: 'TNS type', value: type },
  ].filter(Boolean),
  ...rest,
});

const FIRST = '2026-11-11T05:39:00Z';
const LAST = '2026-12-29T02:45:00Z';
const point = (band, time, flux_ujy) => ({ id: `${band}${time}`, band, time, flux_ujy, flux_err_ujy: 0.2 });

/** moves: { band: [direction, percent, firstFlux, lastFlux] } */
function historyWith(moves, { first = FIRST, last = LAST, ...rest } = {}) {
  const points = Object.entries(moves)
    .flatMap(([band, [, , a = 20, b = 10]]) => [point(band, first, a), point(band, last, b)])
    .sort((a, b) => a.time.localeCompare(b.time));
  return {
    total_sightings: points.length, first_seen: first, points, not_comparable: 0, unusable: 0,
    trends: Object.entries(moves).map(([band, [direction, percent_change = null, a, b]]) => ({
      band, direction, percent_change, first_flux_ujy: a, last_flux_ujy: b, first_night: first.slice(0, 10), last_night: last.slice(0, 10),
    })),
    ...rest,
  };
}
const FADING = { r: ['fading', -34.4], i: ['fading', -29.7], z: ['fading', -33.6] };
const words = (alert, history) => rubinWording(alert, history, NOW);
const everything = (w) => JSON.stringify({ ...w, note: w.spotted.note(30, true) });

describe('name and links', () => {
  it('uses a temporary TNS name and explains it', () => {
    const w = words(alertWith());
    expect(w.title).toBe('AT 2026afmb');
    expect(w.kicker).toBe('Rubin alert, already on the official discovery list');
    expect(w.nameNote).toBe('“AT” is a temporary name. It means nobody had confirmed what this is when the alert was sent.');
    expect(w.tnsUrl).toBe('https://www.wis-tns.org/object/2026afmb');
    expect(w.finkUrl).toBe('https://lsst.fink-portal.org/171141216510410769');
  });

  it('reports a listed type, and the ending of the scores agrees with it', () => {
    const w = words(alertWith({ name: 'SN 2026afmi', type: 'SN II' }));
    expect(w.nameNote).toBe('The official discovery list (TNS) gave its type as SN II when the alert was sent.');
    expect(w.tnsUrl).toBe('https://www.wis-tns.org/object/2026afmi');
    expect(w.scoresEnding).toBe('These are model scores, not proof. TNS already listed a type, SN II, when the alert was sent.');
    expect(everything(w)).not.toMatch(/nobody had confirmed|Only a spectrum/);
  });

  it('does not say nobody had confirmed an AT that has a type', () => {
    expect(words(alertWith({ type: 'CV' })).nameNote).toContain('gave its type as CV');
  });

  it('falls back to the class name and offers no TNS link', () => {
    const w = words(alertWith({ name: null }));
    expect(w.title).toBe('Likely Supernova');
    expect(w.tnsUrl).toBeNull();
    expect(w.nameNote).toContain('not a confirmed type');
    expect(w.kicker).not.toContain('discovery list');
    expect(w.scoresEnding).toBe('These are model scores, not proof. Only a spectrum can confirm what it is.');
  });
});

describe('the first sentences', () => {
  it('compares with the older photo when there is no history', () => {
    expect(words(alertWith()).lead).toEqual(["Something in Fornax is brighter than in Rubin's older photo."]);
    expect(words(alertWith({ flux: -5 })).lead).toEqual(["Something in Fornax is fainter than in Rubin's older photo."]);
  });

  it('says fading when every filter agrees, and counts from the history', () => {
    const w = words(alertWith(), historyWith(FADING, { total_sightings: 38, first_seen: '2026-10-30T03:15:01Z' }));
    expect(w.lead).toEqual([
      'Something in Fornax has been fading since November.',
      'Rubin has seen it 38 times since October 30.',
    ]);
  });

  it('gives the day for a short history and the year for an old one', () => {
    const short = historyWith({ z: ['brightening', 20] }, { first: '2026-12-26T08:00:00Z' });
    expect(words(alertWith(), short).lead[0]).toBe('Something in Fornax has been brightening since December 26.');
    const old = historyWith(FADING, { first_seen: '2025-11-05T06:00:00Z' });
    expect(words(alertWith(), old).lead[1]).toBe('Rubin has seen it 6 times since November 5, 2025.');
  });

  it('puts a movement that is over in the past', () => {
    const over = historyWith(FADING, { first: '2026-05-02T05:00:00Z', last: '2026-07-01T05:00:00Z' });
    const w = words(alertWith(), over);
    expect(w.lead[0]).toBe('Something in Fornax faded between May and July.');
    expect(w.chart.title).toBe('Faded between May and July');
  });

  it.each([
    ['disagree', { g: ['fading', -40], z: ['brightening', 40] }],
    ['are steady', { r: ['steady', 2], i: ['steady', -3] }],
    ['only partly move', { r: ['fading', -40], i: ['steady', -3] }],
  ])('claims no direction when the filters %s', (_, moves) => {
    const w = words(alertWith(), historyWith(moves));
    expect(w.lead[0]).toBe("Something in Fornax is brighter than in Rubin's older photo.");
    expect(w.chart.title).toBe('Brightness over time');
    expect(everything(w).replace('is brightened separately', '')).not.toMatch(
      /fading|brightening|faded|brightened|dropped|grown/i,
    );
  });

  it.each([[1, 'once, on'], [2, 'twice since'], [3, '3 times since']])('counts %i as "%s"', (n, text) => {
    const w = words(alertWith(), historyWith(FADING, { total_sightings: n }));
    expect(w.lead[1]).toBe(`Rubin has seen it ${text} November 11.`);
  });
});

// What the backend answers for the real object 171264332352454737 (SN 2026akxw),
// fetched on 2026-12-30: its trends, and in each filter the points of its first and
// last night, plus g on the night it turned.
const AKXW = {
  total_sightings: 44, first_seen: '2026-11-27T05:55:19.267Z', not_comparable: 0, unusable: 0,
  points: [
    point('i', '2026-11-27T05:55:19Z', 7.12), point('g', '2026-11-27T06:08:36Z', 8.65),
    point('r', '2026-11-28T01:23:08Z', 23.02), point('z', '2026-11-28T01:26:29Z', 15.66),
    point('g', '2026-12-15T02:20:24Z', 169.89), point('g', '2026-12-15T02:21:00Z', 168.68),
    point('z', '2026-12-20T03:15:04Z', 197.87), point('r', '2026-12-28T01:50:31Z', 215.42),
    point('g', '2026-12-29T01:28:10Z', 114.29), point('i', '2026-12-29T01:34:12Z', 229.83),
  ],
  trends: [
    { band: 'g', direction: 'peaked', percent_change: null, first_night: '2026-11-26', last_night: '2026-12-28', first_flux_ujy: 8.6471, last_flux_ujy: 113.1526, turn_night: '2026-12-14', turn_flux_ujy: 169.2879 },
    { band: 'r', direction: 'brightening', percent_change: 835.7, first_night: '2026-11-27', last_night: '2026-12-27', first_flux_ujy: 23.0227, last_flux_ujy: 215.4209 },
    { band: 'i', direction: 'brightening', percent_change: 3128.2, first_night: '2026-11-26', last_night: '2026-12-28', first_flux_ujy: 7.0954, last_flux_ujy: 229.0576 },
    { band: 'z', direction: 'brightening', percent_change: 1159.5, first_night: '2026-11-27', last_night: '2026-12-19', first_flux_ujy: 15.6559, last_flux_ujy: 197.181 },
  ],
};
const UP = ['brightening', 40, 10, 14];

/** peaks: { band: turn_night }. Each gets a sighting at 02:00 UTC, on the next UTC day. */
function peakedHistory(peaks, others = {}, range = {}) {
  const moves = Object.fromEntries(Object.keys(peaks).map((band) => [band, ['peaked', null, 10, 14]]));
  const history = historyWith({ ...moves, ...others }, range);
  for (const trend of history.trends) if (peaks[trend.band]) trend.turn_night = peaks[trend.band];
  const turns = Object.entries(peaks).map(([band, night]) =>
    point(band, new Date(Date.parse(`${night}T02:00:00Z`) + 86400000).toISOString(), 20));
  history.points = [...history.points, ...turns].sort((a, b) => a.time.localeCompare(b.time));
  return history;
}

describe('a change of direction', () => {
  it('says the real SN 2026akxw brightened and has started to fade in green', () => {
    const w = words(alertWith({ flux: 114292.24, name: 'SN 2026akxw', type: 'SN IIb', constellation: 'Phoenix' }), AKXW);
    expect(w.lead).toEqual([
      'Something in Phoenix brightened, and has started to fade in green.',
      'Rubin has seen it 44 times since November 27.',
    ]);
    expect(w.chart.title).toBe('Brightened, then started to fade');
    // The night of December 14 in Chile. Its sightings are at 02:20 UTC on December 15.
    expect(w.chart.text).toBe(
      'It brightened at first. In green, the brightest night was around December 15 and it has faded since. ' +
      'The other filters do not show a clear fade yet.',
    );
    expect(everything(w)).not.toMatch(/has been brightening|has grown|\d% in/);
  });

  it.each([
    ['every filter peaked', { g: '2026-12-14', r: '2026-12-14' }, {},
      'In green and red, the brightest night was around December 15 and it has faded since.'],
    ['nights 3 days apart share the date between them', { g: '2026-12-12', r: '2026-12-15' }, {},
      'In green and red, the brightest night was around December 14 and it has faded since.'],
    ['nights 4 days apart have no shared date', { g: '2026-12-11', r: '2026-12-15' }, {},
      'In green and red, it has faded since its brightest night.'],
    ['one other filter', { g: '2026-12-14' }, { r: UP },
      'In green, the brightest night was around December 15 and it has faded since. The other filter does not show a clear fade yet.'],
    ['three colours', { g: '2026-12-14', r: '2026-12-14', i: '2026-12-14', z: '2026-12-14' }, {},
      'In green, red and infrared, the brightest night was around December 15 and it has faded since.'],
    ['only some infrared filters', { i: '2026-12-14' }, { z: UP },
      'In infrared (i), the brightest night was around December 15 and it has faded since. The other filter does not show a clear fade yet.'],
  ])('words a peak: %s', (_, peaks, others, text) => {
    expect(words(alertWith(), peakedHistory(peaks, others)).chart.text).toBe(`It brightened at first. ${text}`);
  });

  it('puts a peak that is over in the past', () => {
    const range = { first: '2026-05-02T05:00:00Z', last: '2026-07-01T05:00:00Z' };
    const w = words(alertWith(), peakedHistory({ g: '2026-06-01' }, { r: UP }, range));
    expect(w.lead[0]).toBe('Something in Fornax brightened, and then faded in green.');
    expect(w.chart.title).toBe('Brightened, then faded');
    expect(w.chart.text).toBe(
      'It brightened at first. In green, the brightest night was around June 2 and it faded after that. ' +
      'The other filter did not show a clear fade.',
    );
    const apart = words(alertWith(), peakedHistory({ g: '2026-05-20', r: '2026-06-01' }, {}, range));
    expect(apart.chart.text).toBe('It brightened at first. In green and red, it faded after its brightest night.');
  });

  it.each([
    ['a dip', { r: ['dipped'] }],
    ['both ways', { r: ['varied'] }],
    ['a peak, a fade and a rise', { g: ['peaked'], r: ['fading', -40], i: UP }],
    ['a peak and an unclear filter', { g: ['peaked'], r: ['unclear'] }],
    ['a peak, a fade and an unclear filter', { g: ['peaked'], r: ['fading', -40], i: ['unclear'] }],
    ['a peak and no change', { g: ['peaked'], r: ['steady', 2] }],
    ['a peak and a dip', { g: ['peaked'], r: ['dipped'] }],
    ['no change and a dip', { g: ['steady', 1], r: ['dipped'] }],
  ])('claims no direction for %s', (_, moves) => {
    const w = words(alertWith(), historyWith(moves));
    expect(w.lead[0]).toBe("Something in Fornax is brighter than in Rubin's older photo.");
    expect(w.chart.title).toBe('Brightness over time');
    expect(w.chart.text).toBe('Its brightness has gone up and down, so there is no single direction.');
    expect(everything(w)).not.toMatch(/No clear change/);
    const old = historyWith(moves, { first: '2026-05-02T05:00:00Z', last: '2026-07-01T05:00:00Z' });
    expect(words(alertWith(), old).chart.text).toBe('Its brightness went up and down, so there is no single direction.');
  });

  const DOWN = ['fading', -40, 14, 10];

  it('says fading after a peak when the other filters only faded', () => {
    const w = words(alertWith(), peakedHistory({ r: '2026-12-14' }, { i: DOWN, z: DOWN }));
    expect(w.lead[0]).toBe('Something in Fornax is fading in every filter that can be compared fairly.');
    expect(w.chart.title).toBe('Fading after a peak');
    expect(w.chart.text).toBe(
      'In red, the brightest night was around December 15 and it has faded since. The other filters show only fading.',
    );
    const apart = words(alertWith(), peakedHistory({ g: '2026-12-01', r: '2026-12-14' }, { z: DOWN }));
    expect(apart.chart.text).toBe('In green and red, it has faded since its brightest night. The other filter shows only fading.');
  });

  it('puts fading after a peak in the past, and never calls a loss extra light', () => {
    const range = { first: '2026-05-02T05:00:00Z', last: '2026-07-01T05:00:00Z' };
    const old = words(alertWith(), peakedHistory({ r: '2026-06-01' }, { i: DOWN }, range));
    expect(old.lead[0]).toBe('Something in Fornax faded in every filter that can be compared fairly.');
    expect(old.chart.title).toBe('Faded after a peak');
    expect(old.chart.text).toBe('In red, the brightest night was around June 2 and it faded after that. The other filter showed only fading.');

    const below = peakedHistory({ r: '2026-12-14' }, { i: DOWN });
    below.points = below.points.map((p) => ({ ...p, flux_ujy: p.flux_ujy - 40 }));
    const w = words(alertWith({ flux: -31113 }), below);
    expect(w.lead[0]).toBe("Something in Fornax is fainter than in Rubin's older photo, and is fading in every filter that can be compared fairly.");
    expect(everything(w)).not.toMatch(/extra light/i);
  });

  it.each([
    ['alone', { i: ['unclear'] }],
    ['beside a fade', { r: ['fading', -40], i: ['unclear'] }],
    ['beside no change', { r: ['steady', 2], i: ['unclear'] }],
  ])('claims nothing for an unclear filter %s', (_, moves) => {
    for (const [flux, side] of [[5, 'brighter'], [-5, 'fainter']]) {
      const w = words(alertWith({ flux }), historyWith(moves));
      expect(w.lead[0]).toBe(`Something in Fornax is ${side} than in Rubin's older photo.`);
      expect(w.chart.title).toBe('Brightness over time');
      expect(w.chart.text).toBe('There are signs of a change, but they are not clear enough to be sure of the direction.');
    }
    const old = historyWith(moves, { first: '2026-05-02T05:00:00Z', last: '2026-07-01T05:00:00Z' });
    expect(words(alertWith(), old).chart.text).toBe('There were signs of a change, but they were not clear enough to be sure of the direction.');
  });

  it('never blames the number of sightings for an unclear filter', () => {
    const history = historyWith({ i: ['unclear'] });
    history.points = Array.from({ length: 12 }, (_, n) =>
      point('i', new Date(Date.parse(FIRST) + n * 4 * 86400000).toISOString(), n === 5 ? 12 : 10));
    history.total_sightings = 12;
    const w = words(alertWith(), history);
    expect(w.lead[1]).toBe('Rubin has seen it 12 times since November 11.');
    expect(w.chart.text).toContain('not clear enough');
    expect(everything(w)).not.toMatch(/(enough|few|more) sightings|only \w+ sightings?/i);
  });

  it('never calls a turn below zero extra light', () => {
    const history = peakedHistory({ g: '2026-12-14' });
    history.points = history.points.map((p) => ({ ...p, flux_ujy: p.flux_ujy - 40 }));
    const w = words(alertWith({ flux: -31113 }), history);
    expect(w.lead.slice(0, 2)).toEqual([
      "Something in Fornax is fainter than in Rubin's older photo.",
      'It brightened, and has started to fade in green.',
    ]);
    expect(everything(w)).not.toMatch(/extra light/i);
    expect(words(alertWith({ flux: -5 }), historyWith({ r: ['dipped'] })).lead[0])
      .toBe("Something in Fornax is fainter than in Rubin's older photo.");
  });
});

describe('negative flux', () => {
  const moves = { r: ['fading', null, -20, -30], z: ['fading', null, -35, -42] };

  it('never calls a loss extra light, before or after the history loads', () => {
    for (const history of [null, historyWith(moves), historyWith({ r: ['brightening', null, -30, -20] })]) {
      const w = words(alertWith({ flux: -31113 }), history);
      expect(everything(w)).not.toMatch(/extra light/i);
      expect(w.lead[0]).toContain("fainter than in Rubin's older photo");
      expect(w.spotted.difference.title).toBe('What changed');
    }
  });

  it('gives the direction without a percentage and explains zero', () => {
    const w = words(alertWith({ flux: -31113 }), historyWith(moves));
    expect(w.lead[0]).toBe("Something in Fornax is fainter than in Rubin's older photo, and has been fading since November.");
    expect(w.chart.text).toMatch(/^Over seven weeks it got fainter in every filter that can be compared fairly\./);
    expect(w.chart.caption).toContain('below zero is fainter');
    expect(w.comparison).toMatch(/^Fainter than the reference image\./);
    expect(w.scale.map((f) => f.headline)).toEqual(['About 96 times the noise']);
  });

  it('labels a gain as extra light', () => {
    expect(words(alertWith()).spotted.difference.title).toBe('Leaves the extra light');
  });
});

describe('the brightness history', () => {
  it('groups the infrared filters', () => {
    expect(words(alertWith(), historyWith(FADING)).chart.text).toMatch(
      /^In seven weeks its extra light has dropped by about 34% in red and 30% to 34% in infrared\./,
    );
  });

  it('says how many times brighter when the light at least doubled', () => {
    // The real first and last nights of SN 2026akxw, as if g had not turned.
    const grown = { r: ['brightening', 835.7, 23.0227, 215.4209], i: ['brightening', 3128.2, 7.0954, 229.0576], z: ['brightening', 1159.5, 15.6559, 197.181] };
    expect(words(alertWith(), historyWith(grown, { first: '2026-11-27T05:55:00Z' })).chart.text).toMatch(
      /^In five weeks its extra light has grown to about 9\.4 times what it was in red and 13 to 32 times in infrared\. How/,
    );
  });

  it.each([
    ['exactly double', { r: [10, 20] }, '2 times what it was in red'],
    ['below 10', { r: [10, 90.4] }, '9 times what it was in red'],
    ['just below 10', { r: [10, 99.6] }, '10 times what it was in red'],
    ['from 10', { r: [10, 125] }, '13 times what it was in red'],
    ['one filter doubled, one did not', { g: [10, 13], r: [10, 25] }, '1.3 times what it was in green and 2.5 times in red'],
    ['a range that rounds to one number', { i: [10, 30.1], z: [10, 30.2] }, '3 times what it was in infrared'],
  ])('writes the ratio: %s', (_, fluxes, text) => {
    const moves = Object.fromEntries(Object.entries(fluxes)
      .map(([band, [a, b]]) => [band, ['brightening', 100 * (b / a - 1), a, b]]));
    const { text: written } = words(alertWith(), historyWith(moves)).chart;
    expect(written).toContain(`its extra light has grown to about ${text}. How`);
    expect(written).not.toContain('%');
  });

  it('keeps percentages for smaller gains and for every drop', () => {
    const text = (moves) => words(alertWith(), historyWith(moves)).chart.text;
    expect(text({ r: ['brightening', 99, 10, 19.9] })).toContain('has grown by about 99% in red.');
    expect(text({ r: ['fading', -90, 100, 10] })).toContain('has dropped by about 90% in red.');
    expect(text({ r: ['fading', -90, 100, 10] })).not.toContain('times');
  });

  it('gives no number when a flux is not above zero', () => {
    const { text } = words(alertWith(), historyWith({ r: ['brightening', null, -5, 20], i: ['brightening', 300, 5, 20] })).chart;
    expect(text).toMatch(/^Over seven weeks it got brighter in every filter/);
    expect(text).not.toMatch(/times|%/);
  });

  it('explains what was left out', () => {
    const chart = (extra) => words(alertWith(), historyWith(FADING, extra)).chart;
    expect(chart({}).leftOut).toBeNull();
    expect(chart({ total_sightings: 15, not_comparable: 9 }).leftOut).toBe(
      "Showing 6 of 15 sightings. The others are left out because they can't be compared fairly: " +
      "Fink didn't record which older photo they used, or it was a different one.",
    );
    expect(chart({ total_sightings: 7, not_comparable: 1 }).leftOut).toContain("The other is left out because it can't");
    expect(chart({ total_sightings: 9, not_comparable: 2, unusable: 1 }).leftOut).toMatch(
      /2 are left out because they can't .* 1 is left out because a time, filter or brightness is missing\.$/,
    );
  });

  it.each([
    [{ total_sightings: 0, points: [] }, 'Fink returned no sightings of this object.'],
    [{ total_sightings: 1, points: [point('r', LAST, 5)] }, 'Rubin has seen this once so far, so there is nothing to plot yet.'],
    [{ total_sightings: 4, not_comparable: 3, points: [point('r', LAST, 5)] }, 'Only one sighting can be compared fairly so far, so there is nothing to plot yet.'],
    [{ total_sightings: 4, not_comparable: 4, points: [] }, 'None of the sightings can be compared fairly, so there is nothing to plot.'],
  ])('writes a sentence when there is nothing to plot: %j', (extra, message) => {
    const { chart } = words(alertWith(), { ...historyWith({}), first_seen: LAST, trends: [], ...extra });
    expect(chart.message).toBe(message);
  });

  it('describes the chart in words', () => {
    expect(words(alertWith(), historyWith({ r: ['fading', -50] })).chart.summary).toBe(
      'Chart of brightness in microjanskys, Nov 11 to Dec 29. r (red): 2 sightings, 20.0 at first and 10.0 at last.',
    );
  });
});

describe('scale and scores', () => {
  it('rounds to one significant figure and says it is the extra light', () => {
    const [faint, noise] = words(alertWith()).scale;
    expect(faint.headline).toBe('About 800,000 times fainter');
    expect(faint.text).toContain('extra light');
    expect(noise).toEqual({ headline: 'About 96 times the noise', text: 'From the backend.' });
  });

  it.each([[8.49, 0], [8.51, 1]])('shows magnitude %f %i time(s): below 10 it is hidden', (magnitude, count) => {
    const w = words(alertWith({ brightness: { flux_njy: 1, magnitude } }));
    expect(w.scale).toHaveLength(count);
  });

  it.each([
    [1, '100.0%'], [0.9999963, 'over 99.9%'], [0.9995001, 'over 99.9%'], [0.9994, '99.9%'],
    [0.02, '2.0%'], [0.0006, '0.1%'], [0.0004, 'under 0.1%'], [1e-9, 'under 0.1%'], [0, '0.0%'],
  ])('shows a score of %f as %s', (value, text) => {
    expect(scorePercent(value)).toBe(text);
  });

  it.each([
    [1, '1.000'], [0.99996, 'over 0.999'], [0.9996, 'over 0.999'], [0.9994, '0.999'],
    [0.5, '0.500'], [0.0006, '0.001'], [0.0004, 'under 0.001'], [0, '0.000'],
  ])('shows a reliability of %f as %s', (value, text) => {
    expect(reliabilityText(value)).toBe(text);
  });

  it('does not name the CATS class', () => {
    const w = words(alertWith({ classifier_scores: [{ key: 'cats', label: 'x', value: 0.9 }] }));
    expect(w.scores[0].plainLabel).toBe("CATS model's confidence in its own top guess");
  });
});

describe('images', () => {
  it("works the size out from the image's own width", () => {
    const { note } = words(alertWith()).spotted;
    expect(note(30, true)).toContain('about 6 arcseconds, a tiny speck at the centre of the circle above');
    expect(note(50, false)).toContain('about 10 arcseconds, a tiny speck of sky');
    expect(note(null, true)).not.toContain('arcseconds');
  });
});

it('leaves out every sentence whose value is missing', () => {
  for (const alert of [{}, { brightness: {}, crossmatch: [] }, { brightness: { flux_njy: 0 } }]) {
    const text = everything(words(alert));
    expect(text).not.toMatch(/undefined|NaN|Invalid|—| in null|Something in/);
    expect(words(alert).lead).toEqual([]);
  }
});

it('never guesses what the object is', () => {
  for (const flux of [100, -100]) {
    for (const history of [historyWith(FADING), AKXW, historyWith({ r: ['dipped'] })]) {
      expect(everything(words(alertWith({ flux }), history))).not.toMatch(/galaxy|explod|flare|discovered/i);
    }
  }
});
