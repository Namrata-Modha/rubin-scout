/**
 * formatTimeSince: singular units are correct, a time in the future reads
 * "just now", and every other string is what it was before.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { formatTimeSince } from '../lib/cosmos';

const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;
const NOW = new Date('2026-12-17T12:00:00Z');

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
});
afterEach(() => vi.useRealTimers());

const ago = (ms) => formatTimeSince(new Date(NOW.getTime() - ms).toISOString());

describe('formatTimeSince', () => {
  it.each([
    ['0 minutes', 0, '0 minutes ago'],
    ['1 minute', MIN, '1 minute ago'],
    ['2 minutes', 2 * MIN, '2 minutes ago'],
    ['59 minutes', 59 * MIN, '59 minutes ago'],
    ['60 minutes', 60 * MIN, '1 hour ago'],
    ['61 minutes', 61 * MIN, '1 hour ago'],
    ['1 hour', HOUR, '1 hour ago'],
    ['2 hours', 2 * HOUR, '2 hours ago'],
    ['23 hours', 23 * HOUR, '23 hours ago'],
    ['24 hours', 24 * HOUR, '1 day ago'],
    ['1 day', DAY, '1 day ago'],
    ['2 days', 2 * DAY, '2 days ago'],
    ['29 days', 29 * DAY, '29 days ago'],
    ['30 days', 30 * DAY, '1 month ago'],
    ['2 months (60 days)', 60 * DAY, '2 months ago'],
    ['1 year (365 days)', 365 * DAY, '1 year ago'],
    ['2 years (730 days)', 730 * DAY, '2 years ago'],
  ])('%s -> %s', (_label, ms, expected) => {
    expect(ago(ms)).toBe(expected);
  });

  it('reads a time in the future as just now, not a negative age', () => {
    expect(ago(-5 * MIN)).toBe('just now');
    expect(ago(-30_000)).toBe('just now');
  });

  it('keeps the existing output for a missing time', () => {
    expect(formatTimeSince(null)).toBe('unknown');
    expect(formatTimeSince('')).toBe('unknown');
  });
});
