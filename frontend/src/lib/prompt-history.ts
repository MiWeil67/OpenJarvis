import type { ChatMessage } from '../types';

/** Shown in place of a reply that was stopped before its first word. */
export const STOPPED_REPLY = '(Generation stopped)';

const NOT_AN_ANSWER = new Set(['', STOPPED_REPLY, 'Maximum turns reached without a final answer.']);

export interface HistoryWindow {
  /** Past exchanges to keep, besides the new message. */
  exchanges: number;
  withinMs: number;
}

/**
 * Messages to send for the newest one (last in the list). Exchanges without a
 * real answer are left out: small models copy the placeholder back as their
 * reply, or carry out the order that was stopped.
 */
export function promptMessages(messages: ChatMessage[], window?: HistoryWindow): ChatMessage[] {
  const newest = messages[messages.length - 1];
  const kept: ChatMessage[][] = [];
  let exchange: ChatMessage[] = [];
  const close = () => {
    const reply = exchange[exchange.length - 1];
    const failed = reply?.role === 'assistant'
      && (NOT_AN_ANSWER.has(reply.content.trim()) || reply.content.startsWith('Error: '));
    if (exchange.length > 0 && !failed) kept.push(exchange);
    exchange = [];
  };
  for (const message of messages.slice(0, -1)) {
    if (message.role === 'user') close();
    exchange.push(message);
  }
  close();
  if (!window) return [...kept.flat(), newest];
  const recent = kept.filter((e) => newest.timestamp - e[0].timestamp <= window.withinMs);
  return [...recent.slice(-window.exchanges).flat(), newest];
}
