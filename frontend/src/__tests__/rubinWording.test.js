/** Every sentence the Rubin alert page writes. The alerts here are MOCKS. */
import { describe, expect, it } from 'vitest';
import { rubinWording } from '../lib/rubinWording';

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
    trends: Object.entries(moves).map(([band, [direction, percent_change = null]]) => ({
      band, direction, percent_change, first_night: first.slice(0, 10), last_night: last.slice(0, 10),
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
    expect(everything(words(alertWith({ flux }), historyWith(FADING)))).not.toMatch(
      /galaxy|explod|flare|discovered/i,
    );
  }
});
