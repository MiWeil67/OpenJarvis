import { describe, expect, it } from 'vitest';
import type { ChatMessage } from '../types';
import { promptMessages, STOPPED_REPLY } from './prompt-history';

const MINUTE = 60_000;
let id = 0;
const say = (role: 'user' | 'assistant', content: string, minute = 0): ChatMessage => ({
  id: String(id++), role, content, timestamp: minute * MINUTE,
});
const texts = (messages: ChatMessage[]) => messages.map((m) => m.content);

describe('promptMessages', () => {
  it('leaves out stopped, failed and empty exchanges, order included', () => {
    const messages = [
      say('user', 'a'), say('assistant', 'A'),
      say('user', 'allume'), say('assistant', STOPPED_REPLY),
      say('user', 'b'), say('assistant', 'Error: offline'),
      say('user', 'c'), say('assistant', ''),
      say('user', 'new'),
    ];
    expect(texts(promptMessages(messages))).toEqual(['a', 'A', 'new']);
  });

  it('keeps the whole conversation without a window', () => {
    const messages = [say('user', 'a'), say('assistant', 'A'), say('user', 'b'), say('assistant', 'B'), say('user', 'new', 999)];
    expect(promptMessages(messages)).toHaveLength(5);
  });

  it('keeps only recent exchanges with a window', () => {
    const messages = [
      say('user', 'old', 0), say('assistant', 'OLD', 0),
      say('user', 'a', 10), say('assistant', 'A', 10),
      say('user', 'b', 11), say('assistant', 'B', 11),
      say('user', 'c', 12), say('assistant', 'C', 12),
      say('user', 'new', 13),
    ];
    const window = { exchanges: 2, withinMs: 5 * MINUTE };
    expect(texts(promptMessages(messages, window))).toEqual(['b', 'B', 'c', 'C', 'new']);
    expect(texts(promptMessages(messages.slice(0, 3), window))).toEqual(['a']);
  });
});
