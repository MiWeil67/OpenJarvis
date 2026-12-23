import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import '@fontsource-variable/saira';
import '../components/Jarvis/jarvis.css';
import { JarvisOrb } from '../components/Jarvis/JarvisOrb';
import { useSendMessage } from '../hooks/useSendMessage';
import { useSpeech } from '../hooks/useSpeech';
import { useWakeWord } from '../hooks/useWakeWord';
import { fetchHomeSection, HOME_SECTIONS, type HomeSnapshot } from '../lib/home-api';
import { dueLabel, jarvisMode, visibleReply, type JarvisMode } from '../lib/jarvis';
import { useAppStore } from '../lib/store';
import { useTtsStore } from '../lib/tts';

const REFRESH_MS = 60_000;
const MAX_ROOMS = 5;
// Enough for "and the kitchen?". Older orders only confuse a small local model.
const RECENT = { exchanges: 1, withinMs: 5 * 60_000 };
const PHRASES = ['Quelle est ma journée ?', 'Quelles lumières sont allumées ?', 'Mets la musique en pause'];
const LABELS: Record<JarvisMode, string> = {
  idle: 'En veille',
  listen: 'Je t’écoute',
  think: 'Je réfléchis',
  speak: 'Je te réponds',
};
const COLORS: Record<JarvisMode, string> = {
  idle: '#9dbfc4',
  listen: '#82f0ff',
  think: '#ffffff',
  speak: '#56dca0',
};

function useClock(): string {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 5000);
    return () => clearInterval(id);
  }, []);
  return now.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
}

/** Each section arrives on its own; `refresh` rereads them after a reply. */
function useHome() {
  const [home, setHome] = useState<Partial<HomeSnapshot>>({});
  const alive = useRef(true);
  const refresh = useCallback((fresh: boolean) => {
    for (const name of HOME_SECTIONS) {
      void fetchHomeSection(name, fresh).then((data) => {
        if (alive.current) setHome((h) => ({ ...h, [name]: data }));
      });
    }
  }, []);
  useEffect(() => {
    alive.current = true;
    refresh(false);
    const id = setInterval(() => {
      if (!document.hidden) refresh(false);
    }, REFRESH_MS);
    return () => {
      alive.current = false;
      clearInterval(id);
    };
  }, [refresh]);
  return { home, refresh };
}

function DayPanel({ home }: { home: Partial<HomeSnapshot> }) {
  const { reminders, mail } = home;
  return (
    <section className="jarvis-panel">
      <h2>Ta journée</h2>
      {reminders?.available && reminders.items.map((r, i) => (
        <div className="jarvis-row" key={`${r.title}-${i}`}>
          <span>{r.title}</span>
          <span style={{ color: 'var(--j-ice)' }}>{dueLabel(r.due)}</span>
        </div>
      ))}
      {(!reminders?.available || reminders.items.length === 0) && (
        <div className="jarvis-row jarvis-muted">
          <span title={reminders && !reminders.available ? reminders.reason : undefined}>
            {!reminders ? 'Lecture des rappels…' : reminders.available ? 'Aucun rappel en cours' : 'Rappels non disponibles'}
          </span>
        </div>
      )}
      <div className="jarvis-row jarvis-muted">
        <span title={mail && !mail.available ? mail.reason : undefined}>
          {!mail ? 'Lecture des mails…'
            : !mail.available ? 'Mails non disponibles'
            : mail.unread === 0 ? 'Aucun mail non lu'
            : `${mail.unread} mail${mail.unread > 1 ? 's' : ''} non lu${mail.unread > 1 ? 's' : ''}`}
        </span>
      </div>
    </section>
  );
}

function HomePanel({ home }: { home: Partial<HomeSnapshot> }) {
  const { lights, music } = home;
  const rooms = lights?.available ? lights.rooms : [];
  return (
    <section className="jarvis-panel">
      <h2>La maison</h2>
      {rooms.slice(0, MAX_ROOMS).map((r) => (
        <div className="jarvis-row" key={r.path}>
          <span>{r.name}</span>
          <span style={{ color: r.on ? '#ffcf94' : 'var(--j-muted)' }}>
            {r.on === 0 ? 'Éteint' : r.on === r.total ? 'Allumé' : `${r.on} sur ${r.total}`}
          </span>
        </div>
      ))}
      {rooms.length > MAX_ROOMS && (
        <div className="jarvis-row jarvis-muted">
          <span>Autres pièces : {rooms.slice(MAX_ROOMS).filter((r) => r.on > 0).length} allumée(s)</span>
        </div>
      )}
      {rooms.length === 0 && (
        <div className="jarvis-row jarvis-muted">
          <span title={lights && !lights.available ? lights.reason : undefined}>
            {!lights ? 'Lecture des lumières…' : lights.available ? 'Aucune lumière trouvée' : 'Homey non disponible'}
          </span>
        </div>
      )}
      <div className="jarvis-row jarvis-muted">
        <span title={music && !music.available ? music.reason : undefined}>
          {!music ? 'Lecture de la musique…'
            : !music.available ? 'Musique non disponible'
            : music.track && music.state === 'playing' ? `${music.track}, ${music.artist}`
            : music.track && music.state === 'paused' ? `En pause : ${music.track}`
            : 'Pas de musique'}
        </span>
      </div>
    </section>
  );
}

export function JarvisPage() {
  const clock = useClock();
  const { home, refresh } = useHome();
  const { send, stop } = useSendMessage();
  const speech = useSpeech();
  const [asked, setAsked] = useState('');
  const [answer, setAnswer] = useState('');
  const [draft, setDraft] = useState('');
  // Bumped by "Interrompre": anything still in flight from before is dropped.
  const turn = useRef(0);

  const stream = useAppStore((s) => s.streamState);
  const settings = useAppStore((s) => s.settings);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const sidebarOpen = useAppStore((s) => s.sidebarOpen);
  const selectedModel = useAppStore((s) => s.selectedModel);
  const voice = useTtsStore((s) => s.state);
  const voiceError = useTtsStore((s) => s.error);
  const voiceAvailable = useTtsStore((s) => s.available);

  // The same two settings as in the chat: replies are read aloud when both are on.
  const voiceWanted = settings.voiceOutputEnabled && settings.voiceAutoplay;
  const voiceOn = voiceWanted && voiceAvailable === true;

  useEffect(() => {
    void useTtsStore.getState().ensureHealth();
    const turns = turn;
    return () => {
      turns.current += 1;
    };
  }, []);
  useEffect(() => {
    if (speech.error) toast.error(speech.error, { duration: 8000 });
  }, [speech.error]);
  useEffect(() => {
    if (voiceError) toast.error(voiceError, { duration: 8000 });
  }, [voiceError]);

  const ask = useCallback(async (text: string) => {
    if (!text.trim()) return;
    const mine = ++turn.current;
    useTtsStore.getState().stop();
    setAsked(text.trim());
    setAnswer('');
    const reply = await send(text, RECENT);
    if (mine !== turn.current) return;
    if (!reply) {
      setAsked('');
      return;
    }
    const spoken = visibleReply(reply.content);
    setAnswer(spoken);
    refresh(true); // the reply may have switched a light or added a reminder
    const { settings: now } = useAppStore.getState();
    const tts = useTtsStore.getState();
    if (!reply.completed || !spoken) return;
    if (!now.voiceOutputEnabled || !now.voiceAutoplay || tts.available !== true) return;
    tts.markAutoSpoken(reply.id);
    void tts.speak(reply.id, spoken);
  }, [send, refresh]);

  const streamed = visibleReply(stream.content);
  const wake = useWakeWord({
    enabled: settings.wakeWordEnabled && speech.available,
    // Deaf while it works or talks, or it would answer its own voice.
    paused: stream.isStreaming || voice !== 'idle' || speech.state !== 'idle',
    onWake: () => {
      turn.current += 1;
      setAsked('');
      setAnswer('');
    },
    onCommand: (text) => void ask(text),
    onSilence: () => setAnswer('Je n’ai rien entendu.'),
    onError: (reason, fatal) => {
      toast.error(reason, { duration: 8000 });
      if (fatal) updateSettings({ wakeWordEnabled: false });
    },
  });
  const hearing = speech.state !== 'idle' ? speech.state
    : wake.phase === 'listening' ? 'recording'
    : wake.phase === 'transcribing' ? 'transcribing'
    : 'idle';
  const mode = jarvisMode({
    speech: hearing,
    streaming: stream.isStreaming,
    replyText: streamed,
    voice,
    voiceOn,
  });

  const interrupt = useCallback(() => {
    turn.current += 1;
    useTtsStore.getState().stop();
    stop();
    if (speech.isRecording) void speech.stopRecording().catch(() => {});
    wake.cancel();
    setAsked('');
    setAnswer('D’accord, j’arrête.');
  }, [speech, stop, wake]);

  const pressOrb = useCallback(async () => {
    if (wake.ready) {
      // The microphone is already open: use it instead of a second one.
      if (wake.phase === 'listening') {
        wake.finish();
        return;
      }
      useTtsStore.getState().stop();
      setAsked('');
      setAnswer('');
      wake.listen();
      return;
    }
    if (!speech.isRecording) {
      useTtsStore.getState().stop(); // or it would hear itself
      setAsked('');
      setAnswer('');
      await speech.startRecording();
      return;
    }
    const mine = turn.current;
    try {
      const text = await speech.stopRecording();
      if (mine !== turn.current) return;
      if (text.trim()) await ask(text);
      else setAnswer('Je n’ai rien entendu.');
    } catch {
      // useSpeech reports the error.
    }
  }, [speech, ask, wake]);

  const caption = mode === 'listen'
    ? wake.phase === 'listening' ? 'Parle, je m’arrête quand tu te tais.' : 'Touche le noyau quand tu as fini.'
    : stream.isStreaming && streamed ? streamed
    : answer || (asked ? `« ${asked} »` : hearing === 'transcribing' ? '…' : 'Bonjour. Que puis-je faire pour toi ?');
  const busy = mode !== 'idle';
  const stateLabel = mode !== 'idle' || !settings.wakeWordEnabled || !speech.available ? LABELS[mode]
    : wake.blocked ? 'Clique sur la page pour réveiller le micro'
    : wake.ready ? 'Dis « Hey Jarvis »'
    : 'J’ouvre le micro…';
  const canTalk = speech.available && !stream.isStreaming && hearing !== 'transcribing';
  const canAsk = !stream.isStreaming && hearing === 'idle' && Boolean(selectedModel);

  return (
    <div className="jarvis" lang="fr">
      <div className="jarvis-inner">
        <header className={`jarvis-top${sidebarOpen ? '' : ' shifted'}`}>
          <h1>Jarvis</h1>
          <button
            type="button"
            className="jarvis-btn"
            aria-pressed={settings.wakeWordEnabled}
            disabled={!speech.available}
            title="Garde le micro ouvert et attend « Hey Jarvis »"
            onClick={() => updateSettings({ wakeWordEnabled: !settings.wakeWordEnabled })}
          >
            {settings.wakeWordEnabled ? 'Hey Jarvis activé' : 'Hey Jarvis coupé'}
          </button>
          <button
            type="button"
            className="jarvis-btn"
            aria-pressed={voiceWanted}
            disabled={voiceAvailable !== true}
            title={voiceAvailable === false ? 'Aucune voix n’est configurée sur le serveur' : undefined}
            onClick={() => {
              if (voiceWanted) useTtsStore.getState().stop();
              updateSettings({ voiceOutputEnabled: !voiceWanted, voiceAutoplay: !voiceWanted });
            }}
          >
            {voiceAvailable === false ? 'Voix non configurée' : voiceWanted ? 'Voix activée' : 'Voix coupée'}
          </button>
          <div className="jarvis-clock">{clock}</div>
        </header>

        <div className="jarvis-mid">
          <DayPanel home={home} />
          <div className="jarvis-core">
            <button
              type="button"
              disabled={!canTalk}
              onClick={() => void pressOrb()}
              aria-label={mode === 'listen' ? 'Arrêter de parler' : 'Parler à Jarvis'}
              title={speech.available ? undefined : 'Aucune reconnaissance vocale n’est configurée sur le serveur'}
            >
              <JarvisOrb mode={mode} />
            </button>
            <div className="jarvis-state" style={{ color: COLORS[mode] }} role="status">{stateLabel}</div>
            <div className={`jarvis-caption${caption.length > 180 ? ' long' : ''}`}>{caption}</div>
          </div>
          <HomePanel home={home} />
        </div>

        <div className="jarvis-bottom">
          <div className="jarvis-chips">
            {busy ? (
              <button type="button" className="jarvis-btn stop" onClick={interrupt}>Interrompre</button>
            ) : PHRASES.map((p) => (
              <button type="button" className="jarvis-btn" key={p} disabled={!canAsk} onClick={() => void ask(p)}>{p}</button>
            ))}
          </div>
          <form
            className="jarvis-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (!canAsk || !draft.trim()) return;
              void ask(draft);
              setDraft('');
            }}
          >
            <input
              id="jarvis-text"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              aria-label="Écrire à Jarvis"
              placeholder={!selectedModel ? 'Choisis d’abord un modèle (⌘K)' : speech.available ? 'Touche le noyau pour parler, ou écris ici' : 'Écris à Jarvis'}
            />
            <button type="submit" className="jarvis-btn" disabled={!canAsk || !draft.trim()}>Envoyer</button>
          </form>
        </div>
      </div>
    </div>
  );
}
