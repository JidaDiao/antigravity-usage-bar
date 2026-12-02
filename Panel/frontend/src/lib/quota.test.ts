import { describe, expect, it } from 'vitest';
import { formatDurationZh, projectBurn, shortFamilyLabel } from './quota';

const H = 3600 * 1000;
const start = Date.parse('2026-12-01T00:00:00+08:00');
const reset = start + 168 * H; // weekly window

describe('projectBurn', () => {
  it('extrapolates the current pace to the reset time', () => {
    // 24h into a 168h window with 20% used -> 140% projected, empties in 96h (before reset).
    const p = projectBurn(0.2, new Date(start).toISOString(), new Date(reset).toISOString(), start + 24 * H);
    expect(p.projectedUsedFraction).toBeCloseTo(1.4, 5);
    expect(p.exhaustInSeconds).toBe(96 * 3600);
    expect(p.exhaustsBeforeReset).toBe(true);
  });

  it('reports a safe pace when the quota outlasts the window', () => {
    const p = projectBurn(0.1, new Date(start).toISOString(), new Date(reset).toISOString(), start + 84 * H);
    expect(p.projectedUsedFraction).toBeCloseTo(0.2, 5);
    expect(p.exhaustsBeforeReset).toBe(false);
  });

  it('refuses to project with too little signal or missing data', () => {
    const iso = (ms: number) => new Date(ms).toISOString();
    expect(projectBurn(0.3, iso(start), iso(reset), start + 1 * H).projectedUsedFraction).toBeNull();
    expect(projectBurn(0, iso(start), iso(reset), start + 30 * H).projectedUsedFraction).toBeNull();
    expect(projectBurn(0.3, null, iso(reset), start + 30 * H).projectedUsedFraction).toBeNull();
    expect(projectBurn(0.3, iso(start), iso(reset), reset + H).projectedUsedFraction).toBeNull();
  });

  it('treats a fully used quota as already exhausted', () => {
    const p = projectBurn(1, new Date(start).toISOString(), new Date(reset).toISOString(), start + 50 * H);
    expect(p.exhaustInSeconds).toBe(0);
    expect(p.exhaustsBeforeReset).toBe(true);
  });
});

describe('labels', () => {
  it('shortens client family labels', () => {
    expect(shortFamilyLabel('Gemini Models')).toBe('Gemini');
    expect(shortFamilyLabel('Claude and GPT models')).toBe('Claude / GPT');
    expect(shortFamilyLabel('Other')).toBe('Other');
  });

  it('formats durations in Chinese units', () => {
    expect(formatDurationZh(25 * 60)).toBe('25分钟');
    expect(formatDurationZh(2 * 3600 + 600)).toBe('2小时10分');
    expect(formatDurationZh(77 * 3600)).toBe('3天5小时');
    expect(formatDurationZh(0)).toBe('');
  });
});
