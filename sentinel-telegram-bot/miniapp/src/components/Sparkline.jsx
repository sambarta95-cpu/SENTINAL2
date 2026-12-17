import React from 'react';

export function Sparkline({ data = [0.1, 0.2, 0.15, 0.3], color = '#38bdf8', area = false, height = 34, width = 96 }) {
  if (!data || data.length < 2) return null;
  const max = Math.max(...data, 0.01);
  const min = Math.min(...data, 0);
  const range = max - min || 1;

  const points = data.map((val, i) => {
    const x = (i / (data.length - 1)) * width;
    const y = height - ((val - min) / range) * (height - 6) - 3;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });

  const pathD = `M ${points.join(' L ')}`;
  const areaD = `${pathD} L ${width},${height} L 0,${height} Z`;

  return (
    <svg width={width} height={height} className="overflow-visible">
      {area && (
        <defs>
          <linearGradient id={`grad-${color.replace('#', '')}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={color} stopOpacity="0.35" />
            <stop offset="100%" stopColor={color} stopOpacity="0.0" />
          </linearGradient>
        </defs>
      )}
      {area && <path d={areaD} fill={`url(#grad-${color.replace('#', '')})`} />}
      <path d={pathD} fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function RiskBadge({ tier }) {
  const styles = {
    BANNED: 'bg-rose-500/20 text-rose-400 border-rose-500/40',
    CRITICAL: 'bg-red-500/20 text-red-400 border-red-500/40 animate-pulse',
    ELEVATED: 'bg-orange-500/20 text-orange-400 border-orange-500/40',
    WATCHING: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
    SAFE: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30',
  };
  return (
    <span className={`px-2.5 py-0.5 text-[10px] font-bold tracking-wider uppercase rounded-md border ${styles[tier] || styles.SAFE}`}>
      {tier}
    </span>
  );
}
