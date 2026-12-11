/** Original decorative line-art for the Studio pattern system. Pure SVG, no external assets. */
import cn from "clsx";

function hash(s: string) {
  let h = 7;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return h;
}

export function Topo({ className, stroke = "var(--forest)", opacity = 0.18 }: { className?: string; stroke?: string; opacity?: number }) {
  return (
    <svg viewBox="0 0 400 400" className={cn("pointer-events-none", className)} aria-hidden fill="none">
      {Array.from({ length: 9 }, (_, i) => {
        const r = 30 + i * 22;
        return (
          <path
            key={i}
            d={`M${200 - r} 200 C ${200 - r} ${200 - r * 0.9}, ${200 + r * 0.7} ${200 - r * 1.05}, ${200 + r} ${200 - r * 0.15} S ${200 + r * 0.4} ${200 + r * 1.05}, ${200 - r * 0.3} ${200 + r * 0.85} S ${200 - r} ${200 + r * 0.3}, ${200 - r} 200Z`}
            stroke={stroke}
            strokeOpacity={opacity}
            strokeWidth="1.2"
          />
        );
      })}
    </svg>
  );
}

export function Rings({ className, stroke = "var(--forest)", opacity = 0.16, count = 6 }: { className?: string; stroke?: string; opacity?: number; count?: number }) {
  return (
    <svg viewBox="0 0 200 200" className={cn("pointer-events-none", className)} aria-hidden fill="none">
      {Array.from({ length: count }, (_, i) => (
        <circle key={i} cx="100" cy="100" r={12 + i * (86 / count)} stroke={stroke} strokeOpacity={opacity} strokeWidth="1" strokeDasharray={i % 2 ? "2 5" : undefined} />
      ))}
    </svg>
  );
}

export function Waves({ className, stroke = "var(--audio-ink)" }: { className?: string; stroke?: string }) {
  return (
    <svg viewBox="0 0 400 120" preserveAspectRatio="none" className={cn("pointer-events-none", className)} aria-hidden fill="none">
      {Array.from({ length: 6 }, (_, i) => (
        <path key={i} d={`M0 ${60 + i * 4} C 70 ${10 + i * 8}, 130 ${110 - i * 6}, 200 ${60 + i * 3} S 330 ${10 + i * 9}, 400 ${60 - i * 2}`} stroke={stroke} strokeOpacity={0.12 + i * 0.05} strokeWidth="1.4" />
      ))}
    </svg>
  );
}

export function Waveform({ seed, progress = 0, bars = 40, className }: { seed: string; progress?: number; bars?: number; className?: string }) {
  const h = hash(seed);
  return (
    <svg viewBox={`0 0 ${bars * 6} 32`} preserveAspectRatio="none" className={cn("h-8 w-full", className)} aria-hidden>
      {Array.from({ length: bars }, (_, i) => {
        const v = 6 + (((h >>> (i % 24)) + i * 7 + ((i * i * 13) % 17)) % 24);
        const on = (i / bars) * 100 < progress;
        return <rect key={i} x={i * 6} y={(32 - v) / 2} width="3" height={v} rx="1.5" fill={on ? "var(--forest)" : "var(--audio-ink)"} opacity={on ? 1 : 0.28} />;
      })}
    </svg>
  );
}

const thumbTones = [
  { bg: "var(--brand-deep)", ink: "var(--paper)", accent: "var(--quiz)" },
  { bg: "var(--info)", ink: "var(--info-ink)", accent: "var(--forest)" },
  { bg: "var(--reading)", ink: "var(--reading-ink)", accent: "var(--forest)" },
  { bg: "var(--forest)", ink: "var(--paper)", accent: "var(--quiz)" },
];

/** Editorial video thumbnail: one of four topic illustrations, chosen by the activity id. */
export function VideoThumb({ seed, className }: { seed: string; className?: string }) {
  const h = hash(seed);
  const variant = h % 4;
  const t = thumbTones[(h >>> 3) % thumbTones.length]!;
  return (
    <svg viewBox="0 0 320 180" className={className} aria-hidden preserveAspectRatio="xMidYMid slice">
      <rect width="320" height="180" fill={t.bg} />
      <g stroke={t.ink} strokeOpacity="0.08">
        {Array.from({ length: 11 }, (_, i) => <line key={i} x1={i * 32} y1="0" x2={i * 32} y2="180" />)}
        {Array.from({ length: 6 }, (_, i) => <line key={i} x1="0" y1={i * 32} x2="320" y2={i * 32} />)}
      </g>
      {variant === 0 && (
        <g>
          {[40, 70, 55, 95, 80, 120].map((v, i) => <rect key={i} x={170 + i * 22} y={150 - v} width="14" height={v} rx="3" fill={i === 5 ? t.accent : t.ink} opacity={i === 5 ? 1 : 0.35} />)}
          <polyline points="30,130 70,110 100,118 135,80 165,92" fill="none" stroke={t.accent} strokeWidth="3" strokeLinecap="round" />
          <circle cx="165" cy="92" r="5" fill={t.accent} />
          <line x1="30" y1="60" x2="300" y2="60" stroke={t.ink} strokeOpacity="0.4" strokeDasharray="4 6" />
        </g>
      )}
      {variant === 1 && (
        <g>
          {[0, 1, 2].map((c) => (
            <g key={c} transform={`translate(${150 + c * 54} 28)`}>
              <rect width="46" height="10" rx="3" fill={t.ink} opacity="0.5" />
              {Array.from({ length: 3 - (c === 1 ? 1 : 0) }, (_, i) => <rect key={i} y={18 + i * 32} width="46" height="26" rx="4" fill={c === 2 && i === 0 ? t.accent : t.ink} opacity={c === 2 && i === 0 ? 1 : 0.22} />)}
            </g>
          ))}
          {[0, 1, 2, 3].map((i) => <rect key={i} x="28" y={40 + i * 26} width={40 + ((h >>> i) % 60)} height="12" rx="6" fill={t.ink} opacity={0.2 + i * 0.1} />)}
        </g>
      )}
      {variant === 2 && (
        <g>
          <ellipse cx="215" cy="125" rx="80" ry="22" fill={t.ink} opacity="0.18" />
          {[150, 190, 235, 278].map((x, i) => (
            <g key={i}>
              <circle cx={x} cy={i % 2 ? 70 : 78} r="13" fill={i === 2 ? t.accent : t.ink} opacity={i === 2 ? 1 : 0.5} />
              <path d={`M${x - 18} ${i % 2 ? 112 : 118} q18 -28 36 0`} fill={i === 2 ? t.accent : t.ink} opacity={i === 2 ? 1 : 0.5} />
            </g>
          ))}
          <rect x="30" y="40" width="80" height="54" rx="6" fill="none" stroke={t.ink} strokeOpacity="0.5" strokeWidth="2" />
          <polyline points="40,82 58,68 74,76 98,52" fill="none" stroke={t.accent} strokeWidth="2.5" />
        </g>
      )}
      {variant === 3 && (
        <g>
          {[[170, 50], [250, 40], [290, 110], [210, 130], [140, 115]].map(([x, y], i, arr) => (
            <g key={i}>
              <line x1={x} y1={y} x2={arr[(i + 1) % arr.length]![0]} y2={arr[(i + 1) % arr.length]![1]} stroke={t.ink} strokeOpacity="0.4" strokeWidth="1.5" />
              <line x1={x} y1={y} x2="215" y2="85" stroke={t.ink} strokeOpacity="0.25" />
            </g>
          ))}
          <rect x="198" y="68" width="34" height="34" rx="6" transform="rotate(45 215 85)" fill={t.accent} />
          {[[170, 50], [250, 40], [290, 110], [210, 130], [140, 115]].map(([x, y], i) => <circle key={i} cx={x} cy={y} r="8" fill={t.bg} stroke={t.ink} strokeWidth="2" />)}
          <circle cx="60" cy="80" r="34" fill="none" stroke={t.ink} strokeOpacity="0.3" strokeDasharray="3 5" />
          <circle cx="60" cy="80" r="18" fill="none" stroke={t.accent} strokeWidth="2.5" />
        </g>
      )}
    </svg>
  );
}

/** Small square cover artwork for audio and reading items. */
export function Cover({ seed, kind, className }: { seed: string; kind: "audio" | "reading"; className?: string }) {
  const h = hash(seed);
  const bg = kind === "audio" ? ["var(--forest)", "var(--info-ink)", "var(--audio-ink)"][h % 3] : ["var(--reading-ink)", "var(--brand-deep)", "var(--reflect-ink)"][h % 3];
  return (
    <svg viewBox="0 0 80 100" className={className} aria-hidden>
      <rect width="80" height="100" rx={kind === "audio" ? 10 : 3} fill={bg} />
      {kind === "reading" && <rect x="0" y="0" width="7" height="100" fill="var(--paper)" opacity="0.15" />}
      {kind === "audio"
        ? Array.from({ length: 4 }, (_, i) => <circle key={i} cx={h % 2 ? 62 : 18} cy="78" r={10 + i * 12} fill="none" stroke="var(--paper)" strokeOpacity={0.5 - i * 0.1} />)
        : (
          <g>
            <rect x="16" y="20" width="48" height="3" fill="var(--paper)" opacity="0.8" />
            <rect x="16" y="28" width="32" height="3" fill="var(--paper)" opacity="0.5" />
            <circle cx={30 + (h % 30)} cy="66" r="14" fill="var(--quiz)" opacity="0.85" />
            <rect x="16" y="84" width="48" height="1" fill="var(--paper)" opacity="0.5" />
          </g>
        )}
    </svg>
  );
}

export function MicArt({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 120 160" className={className} aria-hidden fill="none" stroke="var(--info-ink)" strokeWidth="2.5" strokeLinecap="round">
      <rect x="38" y="12" width="44" height="78" rx="22" fill="var(--paper)" />
      {[30, 42, 54, 66].map((y) => <line key={y} x1="46" y1={y} x2="74" y2={y} strokeOpacity="0.4" />)}
      <path d="M24 64c0 22 16 38 36 38s36-16 36-38" />
      <line x1="60" y1="102" x2="60" y2="134" />
      <line x1="38" y1="138" x2="82" y2="138" />
    </svg>
  );
}

export function BookArt({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 200 140" className={className} aria-hidden fill="none" stroke="var(--reading-ink)" strokeWidth="2">
      <path d="M100 30 C 75 18, 40 18, 16 26 V 122 C 40 114, 75 114, 100 126 Z" fill="var(--paper)" />
      <path d="M100 30 C 125 18, 160 18, 184 26 V 122 C 160 114, 125 114, 100 126 Z" fill="var(--paper)" />
      {[44, 56, 68, 80, 92].map((y) => <line key={y} x1="30" y1={y} x2="86" y2={y - 2} strokeOpacity="0.3" />)}
      {[44, 56, 68, 80].map((y) => <line key={y} x1="114" y1={y - 2} x2="170" y2={y} strokeOpacity="0.3" />)}
      <circle cx="150" cy="96" r="10" fill="var(--quiz)" stroke="none" />
    </svg>
  );
}

export function DocsArt({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 140 140" className={className} aria-hidden fill="var(--paper)" stroke="var(--quiz-ink)" strokeWidth="2">
      <rect x="44" y="14" width="70" height="92" rx="5" transform="rotate(10 79 60)" opacity="0.6" />
      <rect x="34" y="20" width="70" height="92" rx="5" transform="rotate(-4 69 66)" />
      <path d="M48 44h40M48 56h40M48 68h28" transform="rotate(-4 69 66)" strokeOpacity="0.45" />
      <rect x="48" y="84" width="22" height="12" rx="2" transform="rotate(-4 69 66)" fill="var(--quiz)" stroke="none" />
    </svg>
  );
}

export function ScoreRing({ percent, passed, size = 56 }: { percent: number; passed: boolean; size?: number }) {
  const r = 22;
  const c = 2 * Math.PI * r;
  return (
    <svg viewBox="0 0 56 56" width={size} height={size} className="shrink-0" role="img" aria-label={`${percent}%`}>
      <circle cx="28" cy="28" r={r} fill="none" stroke="var(--quiz-ink)" strokeOpacity="0.15" strokeWidth="5" />
      <circle cx="28" cy="28" r={r} fill="none" stroke={passed ? "var(--forest)" : "var(--reflect-ink)"} strokeWidth="5" strokeLinecap="round" strokeDasharray={`${(percent / 100) * c} ${c}`} transform="rotate(-90 28 28)" className="transition-[stroke-dasharray] duration-700" />
      <text x="28" y="32" textAnchor="middle" fontSize="12" fontWeight="700" fill="var(--foreground)" fontFamily="var(--font-sans)">{percent}%</text>
    </svg>
  );
}
