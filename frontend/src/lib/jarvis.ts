import { stripThinkTags } from './message-text';

export type JarvisMode = 'idle' | 'listen' | 'think' | 'speak';

/** What Jarvis is doing, from the microphone, the reply stream and the voice. */
export function jarvisMode(s: {
  speech: 'idle' | 'recording' | 'transcribing';
  streaming: boolean;
  /** Text of the reply received so far, without its reasoning. */
  replyText: string;
  voice: 'idle' | 'loading' | 'speaking';
  /** Whether the finished reply is going to be read aloud. */
  voiceOn: boolean;
}): JarvisMode {
  if (s.speech === 'recording') return 'listen';
  if (s.speech === 'transcribing') return 'think';
  if (s.voice === 'speaking') return 'speak';
  if (s.voice === 'loading') return 'think';
  if (!s.streaming) return 'idle';
  // With the voice off, the written reply is the answer: "speaking" starts
  // with its first words. With it on, that waits for the sound.
  return s.replyText && !s.voiceOn ? 'speak' : 'think';
}

/** Reply text to show, hiding reasoning even while its tag is still open. */
export function visibleReply(raw: string): string {
  return stripThinkTags(raw).replace(/<think>[\s\S]*$/i, '').replace(/\*\*/g, '').trim();
}

/** Short French label for a due date (naive local time from the server). */
export function dueLabel(due: string | null, now = new Date()): string {
  if (!due) return '';
  const d = new Date(due);
  if (Number.isNaN(d.getTime())) return '';
  if (d < now) return 'en retard';
  const midnight = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((midnight(d) - midnight(now)) / 86_400_000);
  if (days === 0) return d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
  if (days === 1) return 'demain';
  return d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' });
}
