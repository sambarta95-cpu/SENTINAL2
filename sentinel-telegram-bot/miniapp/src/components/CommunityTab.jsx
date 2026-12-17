import React, { useEffect, useState } from 'react';
import { Cpu, Globe } from 'lucide-react';
import { apiFetch } from '../api';

export default function CommunityTab() {
  const [info, setInfo] = useState({
    languages: { hinglish: 62, english: 28, hindi: 10 },
    plugins: [
      { id: 1, name: 'Random Pin Every 2h', description: 'Pins a clean recent message every 120 minutes.', plugin_type: 'auto_pin_random', enabled: true },
    ],
  });

  useEffect(() => {
    apiFetch('/api/community').then(setInfo).catch(() => {});
  }, []);

  const totalLang = Object.values(info.languages || {}).reduce((a, b) => a + b, 0) || 1;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
      <div className="glass-card rounded-2xl p-5 space-y-4">
        <div className="flex items-center gap-2 text-white font-bold text-sm">
          <Globe size={16} className="text-cyan-400" /> Multilingual Monitoring Distribution
        </div>
        <div className="space-y-3">
          {Object.entries(info.languages || {}).map(([lang, count]) => {
            const pct = Math.round((count / totalLang) * 100);
            return (
              <div key={lang}>
                <div className="flex justify-between text-xs mb-1">
                  <span className="capitalize text-slate-300">{lang}</span>
                  <span className="font-mono text-cyan-400">{pct}%</span>
                </div>
                <div className="h-2 rounded-full bg-slate-900 overflow-hidden">
                  <div className="h-full bg-gradient-to-r from-cyan-500 to-indigo-500 rounded-full" style={{ width: `${pct}%` }} />
                </div>
              </div>
            );
          })}
        </div>
      </div>

      <div className="glass-card rounded-2xl p-5 space-y-3">
        <div className="flex items-center gap-2 text-white font-bold text-sm">
          <Cpu size={16} className="text-emerald-400" /> AI-Built Sentinel Plugins (/build)
        </div>
        {(info.plugins || []).length === 0 ? (
          <p className="text-xs text-slate-400">No integrated plugins yet. Message Sentinel <code>/build</code> in private chat to create one!</p>
        ) : (
          info.plugins.map((p) => (
            <div key={p.id} className="p-3.5 rounded-xl bg-slate-900/80 border border-slate-800 flex items-center justify-between">
              <div>
                <div className="text-xs font-bold text-white">{p.name}</div>
                <div className="text-[11px] text-slate-400 mt-0.5">{p.description}</div>
              </div>
              <span className={`px-2 py-0.5 rounded text-[10px] font-bold ${p.enabled ? 'bg-emerald-500/20 text-emerald-400' : 'bg-slate-800 text-slate-500'}`}>
                {p.enabled ? 'ACTIVE' : 'PAUSED'}
              </span>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
