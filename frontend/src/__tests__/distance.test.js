import { describe, expect, it } from 'vitest';
import { formatLuminosityDistance } from '../lib/distance';

describe('formatLuminosityDistance', () => {
  it.each([
    [40, 'about 130 million light-years'],
    [2800, 'about 9.1 billion light-years'],
    [20, 'about 65 million light-years'],
    // Either side of 1,000 million, where the unit changes
    [300, 'about 980 million light-years'],
    [306.5, 'about 1.0 billion light-years'],
    [3700, 'about 12 billion light-years'],
  ])('%s Mpc is "%s"', (mpc, text) => {
    expect(formatLuminosityDistance(mpc)).toBe(text);
  });

  it.each([null, undefined])('is null when the distance is %s', (mpc) => {
    expect(formatLuminosityDistance(mpc, 10)).toBeNull();
  });

  it('converts the error the same way, in its own unit', () => {
    expect(formatLuminosityDistance(40, 8)).toBe(
      'about 130 million light-years (±26 million light-years)',
    );
    expect(formatLuminosityDistance(2800, 100)).toBe(
      'about 9.1 billion light-years (±330 million light-years)',
    );
  });

  it.each([null, undefined])('leaves the error out when it is %s', (err) => {
    expect(formatLuminosityDistance(2800, err)).toBe('about 9.1 billion light-years');
  });
});
