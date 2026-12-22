import { describe, expect, it } from 'vitest';
import { dueLabel, jarvisMode, visibleReply } from './jarvis';

const base = {
  speech: 'idle', streaming: false, replyText: '', voice: 'idle', voiceOn: true,
} as const;

describe('jarvisMode', () => {
  it('follows a spoken exchange from start to end', () => {
    expect(jarvisMode(base)).toBe('idle');
    expect(jarvisMode({ ...base, speech: 'recording' })).toBe('listen');
    expect(jarvisMode({ ...base, speech: 'transcribing' })).toBe('think');
    expect(jarvisMode({ ...base, streaming: true })).toBe('think');
    expect(jarvisMode({ ...base, streaming: true, replyText: 'Bon' })).toBe('think');
    expect(jarvisMode({ ...base, voice: 'loading' })).toBe('think');
    expect(jarvisMode({ ...base, voice: 'speaking' })).toBe('speak');
  });

  it('answers in writing when the voice is off', () => {
    const silent = { ...base, voiceOn: false, streaming: true };
    expect(jarvisMode(silent)).toBe('think');
    expect(jarvisMode({ ...silent, replyText: 'Bonjour' })).toBe('speak');
  });
});

describe('visibleReply', () => {
  it('hides reasoning, finished or not', () => {
    expect(visibleReply('<think>secret</think>Bonjour')).toBe('Bonjour');
    expect(visibleReply('<think>secret')).toBe('');
  });
});

describe('dueLabel', () => {
  const now = new Date(2026, 11, 22, 10, 0);
  it.each([
    [null, ''],
    ['2026-12-22T09:00', 'en retard'],
    ['2026-12-22T18:30', '18:30'],
    ['2026-12-23T00:05', 'demain'],
    ['2027-01-05T09:00', '5 janv.'],
  ])('%s -> %s', (due, label) => {
    expect(dueLabel(due, now)).toBe(label);
  });
});
