import React, { useEffect, useState } from 'react';
import { Fingerprint } from 'lucide-react';
import { apiFetch } from '../api';

export default function BanEvadersTab() {
  const [matches, setMatches] = useState([]);

  useEffect(() => {
    apiFetch('/api/ban-evaders')
      .then(setMatches)
      .catch(() =>
        setMatches([
          {
            id: 1,
            suspect_username: 'AltAccount_99',
            banned_username: 'BannedUser',
            similarity_score: 87.4,
            match_signals: ['Time signature 89%', 'Vocabulary fingerprint 86%'],
            status: 'OPEN',
          },
        ])
      );
  }, []);

  return (
    <div className="space-y-4">
      {matches.length === 0 ? (
        <div className="glass-card rounded-2xl p-8 text-center text-sm text-slate-400">
          No ban evader fingerprint matches detected. Sentinel is actively profiling behavioral signatures.
        </div>
      ) : (
        matches.map((m) => (
          <div key={m.id} className="glass-card rounded-2xl p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div className="flex items-start gap-3">
              <div className="p-2.5 rounded-xl bg-indigo-500/20 text-indigo-400"><Fingerprint size={20} /></div>
              <div>
                <div className="text-sm font-bold text-white">
                  @{m.suspect_username} <span className="text-slate-500 font-normal">matches banned</span> @{m.banned_username}
                </div>
                <div className="flex flex-wrap gap-2 mt-2">
                  {(m.match_signals || []).map((s, i) => (
                    <span key={i} className="px-2.5 py-0.5 rounded-md bg-slate-900 border border-slate-700 text-[11px] text-cyan-300">
                      {s}
                    </span>
                  ))}
                </div>
              </div>
            </div>
            <div className="text-right">
              <div className="text-2xl font-extrabold text-rose-400 font-mono">{m.similarity_score}%</div>
              <div className="text-[10px] uppercase tracking-wider text-slate-500">Match Confidence</div>
            </div>
          </div>
        ))
      )}
    </div>
  );
}
