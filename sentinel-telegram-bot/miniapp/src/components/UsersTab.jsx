import React, { useEffect, useState } from 'react';
import { Search } from 'lucide-react';
import { apiFetch } from '../api';
import { RiskBadge } from './Sparkline';

export default function UsersTab({ fallbackUsers = [] }) {
  const [users, setUsers] = useState(fallbackUsers);
  const [search, setSearch] = useState('');
  const [tier, setTier] = useState('ALL');
  const [selected, setSelected] = useState(null);

  useEffect(() => {
    apiFetch(`/api/users?search=${encodeURIComponent(search)}&tier=${tier}`)
      .then((res) => setUsers(res.items || []))
      .catch(() => setUsers(fallbackUsers));
  }, [search, tier]);

  return (
    <div className="space-y-4">
      <div className="glass-card rounded-2xl p-4 flex flex-col sm:flex-row gap-3 items-center justify-between">
        <div className="relative w-full sm:w-80">
          <Search size={15} className="absolute left-3 top-2.5 text-slate-500" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search 30k+ members by @username..."
            className="w-full pl-9 pr-3 py-2 rounded-xl bg-slate-900/90 border border-slate-800 text-sm text-white focus:outline-none focus:border-cyan-500"
          />
        </div>
        <div className="flex flex-wrap gap-1.5">
          {['ALL', 'CRITICAL', 'ELEVATED', 'WATCHING', 'BANNED', 'SAFE'].map((t) => (
            <button
              key={t}
              onClick={() => setTier(t)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
                tier === t ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-500/40' : 'bg-slate-900 text-slate-400 border border-slate-800'
              }`}
            >
              {t}
            </button>
          ))}
        </div>
      </div>

      <div className="glass-card rounded-2xl p-4 overflow-x-auto">
        <table className="w-full text-left">
          <thead>
            <tr className="text-[10px] uppercase tracking-wider text-slate-500 border-b border-slate-800">
              <th className="pb-2">Member</th>
              <th className="pb-2">Tier</th>
              <th className="pb-2">Warnings</th>
              <th className="pb-2">Messages</th>
              <th className="pb-2 text-right">Risk Score</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60 text-sm">
            {users.map((u) => (
              <tr key={u.id} onClick={() => setSelected(u)} className="cursor-pointer hover:bg-slate-800/40">
                <td className="py-3 font-semibold text-white">@{u.username}</td>
                <td className="py-3"><RiskBadge tier={u.risk_tier} /></td>
                <td className="py-3 text-slate-300">{u.warnings_count}</td>
                <td className="py-3 text-slate-400">{u.total_messages}</td>
                <td className="py-3 text-right font-mono text-cyan-300 font-bold">{Number(u.risk_score).toFixed(2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {selected && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4" onClick={() => setSelected(null)}>
          <div className="glass-card rounded-2xl p-6 max-w-md w-full space-y-3" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between">
              <h3 className="text-lg font-bold text-white">@{selected.username}</h3>
              <RiskBadge tier={selected.risk_tier} />
            </div>
            <p className="text-xs text-slate-400">Telegram ID: <span className="font-mono text-slate-200">{selected.telegram_id}</span></p>
            <div className="p-3 rounded-xl bg-slate-900/90 border border-slate-800 text-xs text-slate-300">
              <div className="text-cyan-400 font-semibold mb-1">Sentinel AI Behavioral Dossier</div>
              {selected.ai_review_summary || 'Active 24/7 monitoring enabled. No severe anomalies recorded.'}
            </div>
            <button onClick={() => setSelected(null)} className="w-full py-2 rounded-xl bg-cyan-500/20 text-cyan-300 font-semibold text-xs border border-cyan-500/40">
              Close Dossier
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
