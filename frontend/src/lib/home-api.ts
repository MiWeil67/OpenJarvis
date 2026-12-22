import { apiFetch } from './api';

type Section<T> = ({ available: true } & T) | { available: false; reason?: string };

export interface Room {
  path: string;
  name: string;
  on: number;
  total: number;
}

export interface HomeSnapshot {
  lights: Section<{ rooms: Room[] }>;
  music: Section<{ state: string; track: string; artist: string }>;
  reminders: Section<{ items: { title: string; due: string | null }[] }>;
  mail: Section<{ unread: number }>;
}

export const HOME_SECTIONS = ['lights', 'music', 'reminders', 'mail'] as const;

/** Read one section. Never throws: an unreachable server is "unavailable". */
export async function fetchHomeSection<K extends keyof HomeSnapshot>(
  name: K,
  fresh = false,
): Promise<HomeSnapshot[K]> {
  try {
    const res = await apiFetch(`/v1/home/${name}${fresh ? '?fresh=true' : ''}`);
    if (!res.ok) return { available: false } as HomeSnapshot[K];
    return await res.json();
  } catch {
    return { available: false } as HomeSnapshot[K];
  }
}
