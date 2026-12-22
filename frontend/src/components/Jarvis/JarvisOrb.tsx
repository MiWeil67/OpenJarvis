import { useEffect, useRef } from 'react';
import type { JarvisMode } from '../../lib/jarvis';

interface Look {
  r: number;
  g: number;
  b: number;
  /** Energy: height of the voice bars. */
  e: number;
  /** Rotation speed of the rings. */
  s: number;
  /** Opalescence: 0 = one plain colour, 1 = shifting milky reflections. */
  o: number;
}

const LOOKS: Record<JarvisMode, Look> = {
  idle: { r: 120, g: 205, b: 216, e: 0.12, s: 0.25, o: 0 },
  listen: { r: 130, g: 240, b: 255, e: 0.65, s: 0.6, o: 0 },
  think: { r: 244, g: 250, b: 255, e: 0.22, s: 2.4, o: 0 },
  speak: { r: 52, g: 205, b: 135, e: 1, s: 0.8, o: 1 },
};

interface Anim {
  look: Look;
  spin: number;
}

function drawOrb(c: HTMLCanvasElement, mode: JarvisMode, anim: Anim, t: number, still: boolean) {
  if (!c.clientWidth) return;
  const d = Math.min(devicePixelRatio || 1, 2), w = Math.round(c.clientWidth * d);
  if (c.width !== w) { c.width = w; c.height = w; }
  const g = c.getContext('2d');
  if (!g) return;
  const k = anim.look;
  const goal = LOOKS[mode];
  for (const n of Object.keys(goal) as (keyof Look)[]) k[n] += (goal[n] - k[n]) * (still ? 1 : 0.06);
  const s = t / 1000;
  anim.spin = still ? 0.6 : anim.spin + k.s * 0.008;
  const a = anim.spin, R = w / 2, TAU = Math.PI * 2;
  const col = (o: number, q?: number) => {
    const m = q === undefined ? 0 : k.o, z = (q || 0) + s * 0.5;
    const v = (n: number, amp: number, ph: number) => Math.max(0, Math.min(255, n + m * amp * Math.sin(z * 2 + ph))) | 0;
    return 'rgba(' + v(k.r, 58, 0) + ',' + v(k.g, 14, 2) + ',' + v(k.b, 60, 3.6) + ',' + o + ')';
  };
  const beat = 0.5 + 0.5 * Math.sin(s * 1.6);
  const talk = 0.55 + 0.45 * Math.sin(s * 9) * Math.sin(s * 3.7);
  g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, w, w); g.translate(R, R);
  const disc = (r: number, stops: [number, number][]) => {
    const f = g.createRadialGradient(0, 0, 0, 0, 0, r);
    stops.forEach((p) => f.addColorStop(p[0], col(p[1])));
    g.fillStyle = f; g.beginPath(); g.arc(0, 0, r, 0, TAU); g.fill();
  };
  const arc = (r: number, from: number, len: number, width: number, o: number) => {
    g.strokeStyle = col(o, from + len / 2); g.lineWidth = width * R; g.beginPath(); g.arc(0, 0, r * R, from, from + len); g.stroke();
  };
  disc(R, [[0, 0.3 + 0.12 * k.e], [0.45, 0.1], [1, 0]]);
  for (let i = 0; i < 120; i++) {
    const q = (i / 120) * TAU + a * 0.15, big = i % 10 === 0;
    g.strokeStyle = col(big ? 0.9 : 0.35, q); g.lineWidth = R * (big ? 0.009 : 0.005);
    g.beginPath(); g.moveTo(Math.cos(q) * R * (big ? 0.9 : 0.93), Math.sin(q) * R * (big ? 0.9 : 0.93));
    g.lineTo(Math.cos(q) * R * 0.96, Math.sin(q) * R * 0.96); g.stroke();
  }
  arc(0.84, 0, TAU, 0.003, 0.4);
  arc(0.84, a, 1.5, 0.022, 0.85); arc(0.84, a + 2.6, 0.5, 0.022, 0.6); arc(0.84, a + 4.1, 0.9, 0.022, 0.4);
  arc(0.77, -a * 1.4, 2.1, 0.008, 0.8); arc(0.77, -a * 1.4 + 3.3, 1.2, 0.008, 0.55);
  for (let i = 0; i < 144; i++) {
    const q = (i / 144) * TAU - Math.PI / 2, m = Math.abs(i - 72) / 72;
    const n = Math.abs(Math.sin(m * 17 + s * 4.2) * 0.5 + Math.sin(m * 41 - s * 6.3) * 0.3 + Math.sin(m * 7 + s * 2.1) * 0.2);
    const h = 0.012 + n * 0.2 * k.e * (mode === 'speak' ? talk + 0.25 : 1);
    g.strokeStyle = col(0.4 + n * 0.6, q); g.lineWidth = R * 0.011; g.lineCap = 'round';
    g.beginPath(); g.moveTo(Math.cos(q) * R * 0.5, Math.sin(q) * R * 0.5);
    g.lineTo(Math.cos(q) * R * (0.5 + h), Math.sin(q) * R * (0.5 + h)); g.stroke();
  }
  g.lineCap = 'butt';
  arc(0.45, 0, TAU, 0.006, 0.7);
  for (let i = 0; i < 24; i++) arc(0.4, (i / 24) * TAU + a * 0.5, 0.16, 0.035, 0.16 + 0.5 * Math.pow(0.5 + 0.5 * Math.sin(i * 0.52 - a * 3), 3));
  const cr = R * (0.27 + 0.015 * beat + 0.035 * k.e * talk);
  disc(cr * 1.35, [[0, 0.6], [0.6, 0.35], [1, 0]]);
  const f = g.createRadialGradient(-cr * 0.2, -cr * 0.25, 0, 0, 0, cr);
  f.addColorStop(0, '#ffffff'); f.addColorStop(0.45, col(0.95)); f.addColorStop(1, col(0.25));
  g.fillStyle = f; g.beginPath(); g.arc(0, 0, cr, 0, TAU); g.fill();
  if (k.o > 0.02) {
    g.save(); g.beginPath(); g.arc(0, 0, cr, 0, TAU); g.clip();
    ['255,190,226', '120,214,255', '250,255,190', '14,160,98'].forEach((c, i) => {
      const q = i * 1.57 + s * (0.5 + i * 0.09), x = Math.cos(q) * cr * 0.6, y = Math.sin(q) * cr * 0.6;
      const b = g.createRadialGradient(x, y, 0, x, y, cr * 0.8);
      b.addColorStop(0, 'rgba(' + c + ',' + 0.52 * k.o + ')'); b.addColorStop(1, 'rgba(' + c + ',0)');
      g.fillStyle = b; g.fillRect(-cr, -cr, cr * 2, cr * 2);
    });
    const h = g.createRadialGradient(-cr * 0.25, -cr * 0.3, 0, -cr * 0.25, -cr * 0.3, cr * 0.6);
    h.addColorStop(0, 'rgba(255,255,255,' + 0.75 * k.o + ')'); h.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = h; g.fillRect(-cr, -cr, cr * 2, cr * 2);
    g.restore();
  }
}

/** Jarvis' face: its colour and movement say what it is doing. */
export function JarvisOrb({ mode }: { mode: JarvisMode }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const animRef = useRef<Anim>({ look: { ...LOOKS.idle }, spin: 0 });

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
    let frame = 0;
    const tick = (t: number) => {
      drawOrb(canvas, mode, animRef.current, reduced.matches ? 4000 : t, reduced.matches);
      frame = reduced.matches ? 0 : requestAnimationFrame(tick);
    };
    const restart = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(tick);
    };
    restart();
    reduced.addEventListener('change', restart);
    const observer = new ResizeObserver(restart);
    observer.observe(canvas);
    return () => {
      cancelAnimationFrame(frame);
      reduced.removeEventListener('change', restart);
      observer.disconnect();
    };
  }, [mode]);

  return <canvas ref={canvasRef} className="jarvis-orb" aria-hidden="true" />;
}
