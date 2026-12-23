import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { buildWsProtocols, buildWsUrl } from '../lib/useAgentEvents';

export type WakePhase = 'waiting' | 'listening' | 'transcribing';

const SAMPLE_RATE = 16_000;
const RETRY_MS = 3_000;

interface Options {
  enabled: boolean;
  /** Stop sending audio, except for an order already being captured. */
  paused: boolean;
  onWake: () => void;
  onCommand: (text: string) => void;
  onSilence: () => void;
  /** `fatal`: it cannot work as things stand, so do not keep trying. */
  onError: (reason: string, fatal: boolean) => void;
}

/** Hands-free listening: the server hears "Hey Jarvis" and returns the order. */
export function useWakeWord(options: Options) {
  const { enabled, paused } = options;
  const [ready, setReady] = useState(false);
  const [blocked, setBlocked] = useState(false);
  const [phase, setPhaseState] = useState<WakePhase>('waiting');
  const [attempt, setAttempt] = useState(0);
  const latest = useRef(options);
  latest.current = options;
  const phaseRef = useRef<WakePhase>('waiting');
  const socket = useRef<WebSocket | null>(null);

  const setPhase = useCallback((next: WakePhase) => {
    phaseRef.current = next;
    setPhaseState(next);
  }, []);
  const tell = useCallback((type: string) => {
    if (socket.current?.readyState === WebSocket.OPEN) {
      socket.current.send(JSON.stringify({ type }));
    }
  }, []);

  useEffect(() => {
    if (!enabled) return;
    let over = false;
    let stream: MediaStream | null = null;
    let context: AudioContext | null = null;
    let ws: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;

    const resume = () => void context?.resume();
    const close = () => {
      if (over) return;
      over = true;
      window.removeEventListener('pointerdown', resume);
      window.removeEventListener('keydown', resume);
      stream?.getTracks().forEach((track) => track.stop());
      void context?.close();
      ws?.close();
      socket.current = null;
      setReady(false);
      setBlocked(false);
      setPhase('waiting');
    };
    const restart = () => {
      if (over) return;
      close();
      retry = setTimeout(() => setAttempt((n) => n + 1), RETRY_MS);
    };
    const fail = (reason: string) => {
      if (over) return;
      close();
      latest.current.onError(reason, true);
    };

    const connect = () => {
      const live = new WebSocket(buildWsUrl(undefined, '/v1/speech/wake'), buildWsProtocols());
      ws = live;
      socket.current = live;
      let started = false;
      live.onclose = restart;
      live.onmessage = (message) => {
        if (over) return;
        const event = JSON.parse(message.data as string) as { type: string; text?: string; reason?: string };
        if (event.type === 'ready') {
          started = true;
          setReady(true);
        } else if (event.type === 'error') {
          const reason = event.reason ?? 'Wake word failed';
          if (!started) {
            fail(reason);
            return;
          }
          setPhase('waiting');
          latest.current.onError(reason, false);
        } else if (event.type === 'wake') {
          // Audio sent just before a pause can still wake it.
          if (latest.current.paused) {
            live.send(JSON.stringify({ type: 'reset' }));
            return;
          }
          setPhase('listening');
          latest.current.onWake();
        } else if (event.type === 'captured') {
          if (phaseRef.current === 'listening') setPhase('transcribing');
        } else if (event.type === 'command' || event.type === 'silence') {
          if (phaseRef.current === 'waiting') return; // cancelled meanwhile
          setPhase('waiting');
          if (event.type === 'command' && event.text) latest.current.onCommand(event.text);
          else latest.current.onSilence();
        }
      };
      return live;
    };

    void (async () => {
      try {
        if (!navigator.mediaDevices?.getUserMedia || typeof AudioWorkletNode === 'undefined') {
          fail('Hands-free listening is not supported in this browser');
          return;
        }
        context = new AudioContext({ sampleRate: SAMPLE_RATE });
        const live = context;
        // Echo cancellation would make macOS turn other sound down for as long
        // as it listens, and it is deaf while Jarvis talks anyway.
        const opened = await navigator.mediaDevices.getUserMedia({
          audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: true },
        });
        if (over) {
          opened.getTracks().forEach((track) => track.stop());
          return;
        }
        stream = opened;
        opened.getAudioTracks()[0].onended = restart; // unplugged
        await live.audioWorklet.addModule(`${import.meta.env.BASE_URL}pcm-worklet.js`);
        if (over) return;
        const node = new AudioWorkletNode(live, 'pcm-worklet', { numberOfOutputs: 0 });
        live.createMediaStreamSource(opened).connect(node);

        // After a reload, browsers keep audio suspended until a click.
        live.onstatechange = () => {
          if (!over) setBlocked(live.state !== 'running');
        };
        setBlocked(live.state !== 'running');
        window.addEventListener('pointerdown', resume);
        window.addEventListener('keydown', resume);
        resume();

        const connection = connect();
        node.port.onmessage = (block: MessageEvent<ArrayBuffer>) => {
          if (connection.readyState !== WebSocket.OPEN) return;
          if (latest.current.paused && phaseRef.current !== 'listening') return;
          connection.send(block.data);
        };
      } catch (err) {
        fail(err instanceof DOMException && err.name === 'NotAllowedError'
          ? 'Microphone access denied'
          : 'Could not open the microphone');
      }
    })();

    return () => {
      clearTimeout(retry);
      close();
    };
  }, [enabled, attempt, setPhase]);

  // What it heard before the pause must not complete a wake word after it.
  useEffect(() => {
    if (!paused && phaseRef.current === 'waiting') tell('reset');
  }, [paused, tell]);

  const listen = useCallback(() => {
    setPhase('listening');
    tell('listen');
  }, [setPhase, tell]);
  const finish = useCallback(() => tell('finish'), [tell]);
  const cancel = useCallback(() => {
    setPhase('waiting');
    tell('reset');
  }, [setPhase, tell]);

  return useMemo(
    () => ({ ready, blocked, phase, listen, finish, cancel }),
    [ready, blocked, phase, listen, finish, cancel],
  );
}
