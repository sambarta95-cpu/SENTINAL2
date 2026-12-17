import React, { useEffect, useState } from 'react';
import { ShieldAlert, Ban, VolumeX, CheckCircle } from 'lucide-react';
import { apiFetch } from '../api';

export default function EscalationsTab({ fallbackEscalations = [] }) {
  const [items, setItems] = useState(fallbackEscalations);

  const load = () => {
    apiFetch('/api/escalations')
      .then(setItems)
      .catch(() => setItems(fallbackEscalations));
  };

  useEffect(load, []);

  const takeAction = async (id, action) => {
    try {
      await apiFetch(`/api/escalations/${id}/action`, {
        method: 'POST',
        body: JSON.stringify({ action }),
      });
      load();
    } catch {
      setItems((prev) =>
        prev.map((e) =>
          e.id === id
            ? { ...e, status: action === 'ban' ? 'APPROVED_BAN' : action === 'keep' ? 'KEPT_MUTED' : 'DISMISSED' }
            : e
        )
      );
    }
  };

  return (
    <div className="space-y-4">
      {items.map((e) => (
        <div key={e.id} className="glass-card rounded-2xl p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <div className="p-2 rounded-xl bg-rose-500/15 text-rose-400"><ShieldAlert size={18} /></div>
              <div>
                <h3 className="text-sm font-bold text-white">{e.title}</h3>
                <p className="text-xs text-slate-400">@{e.username} · Category: {e.violation_category} · Risk {e.risk_score}</p>
              </div>
            </div>
            <span className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-slate-800 text-cyan-300 border border-slate-700">
              {e.status}
            </span>
          </div>

          <p className="text-xs text-slate-300">{e.description}</p>

          {e.proof_message && (
            <div className="p-3 rounded-xl bg-slate-950/80 border border-rose-500/20 text-xs font-mono text-rose-200">
              <div className="text-[10px] uppercase tracking-wider text-rose-400 mb-1">Captured Proof Message</div>
              "{e.proof_message}"
            </div>
          )}

          {e.status === 'PENDING' && (
            <div className="flex flex-wrap gap-2 pt-1">
              <button onClick={() => takeAction(e.id, 'ban')} className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-rose-500/20 hover:bg-rose-500/30 text-rose-300 border border-rose-500/40 text-xs font-bold">
                <Ban size={14} /> Approve Ban
              </button>
              <button onClick={() => takeAction(e.id, 'keep')} className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 text-xs font-bold">
                <VolumeX size={14} /> Keep Muted
              </button>
              <button onClick={() => takeAction(e.id, 'dismiss')} className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-500/30 text-xs font-bold">
                <CheckCircle size={14} /> Unmute &amp; Dismiss
              </button>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
