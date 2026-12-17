import React, { useEffect, useState } from 'react';
import { ShieldCheck, UserPlus, Sparkles } from 'lucide-react';
import { apiFetch } from '../api';

export default function SettingsTab() {
  const [cfg, setCfg] = useState({
    ai_provider: 'gemini',
    ai_model: 'gemini-3.8-flash',
    strictness_level: 'balanced',
    auto_mute_enabled: true,
    approved_admins: [],
  });
  const [newAdminId, setNewAdminId] = useState('');
  const [savedMsg, setSavedMsg] = useState('');

  const load = () => apiFetch('/api/settings').then(setCfg).catch(() => {});
  useEffect(load, []);

  const saveGroupSettings = async (strictness, autoMute) => {
    setCfg((c) => ({ ...c, strictness_level: strictness, auto_mute_enabled: autoMute }));
    try {
      await apiFetch('/api/settings/group', {
        method: 'POST',
        body: JSON.stringify({ strictness_level: strictness, auto_mute_enabled: autoMute }),
      });
      setSavedMsg('Saved!');
      setTimeout(() => setSavedMsg(''), 2000);
    } catch {}
  };

  const addAdmin = async (e) => {
    e.preventDefault();
    if (!newAdminId.trim()) return;
    try {
      await apiFetch('/api/settings/admins', {
        method: 'POST',
        body: JSON.stringify({ telegram_id: Number(newAdminId.trim()) }),
      });
      setNewAdminId('');
      load();
    } catch {}
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
      <div className="glass-card rounded-2xl p-5 space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 font-bold text-white text-sm">
            <Sparkles size={16} className="text-cyan-400" /> AI Engine &amp; Moderation Policy
          </div>
          {savedMsg && <span className="text-xs text-emerald-400 font-semibold">{savedMsg}</span>}
        </div>

        <div className="p-3.5 rounded-xl bg-slate-900/90 border border-slate-800 flex items-center justify-between">
          <div>
            <div className="text-xs text-slate-400">Active AI Provider</div>
            <div className="text-sm font-bold text-white uppercase">{cfg.ai_provider} · <span className="text-cyan-400 font-mono text-xs">{cfg.ai_model}</span></div>
          </div>
          <span className="px-2.5 py-1 rounded-lg bg-emerald-500/15 text-emerald-400 text-[10px] font-bold border border-emerald-500/30">
            CLAUDE-READY
          </span>
        </div>

        <div>
          <label className="text-xs text-slate-400 block mb-2">Moderation Strictness</label>
          <div className="grid grid-cols-3 gap-2">
            {['relaxed', 'balanced', 'strict'].map((lvl) => (
              <button
                key={lvl}
                onClick={() => saveGroupSettings(lvl, cfg.auto_mute_enabled)}
                className={`py-2 rounded-xl text-xs font-bold capitalize border transition ${
                  cfg.strictness_level === lvl
                    ? 'bg-cyan-500/20 text-cyan-300 border-cyan-500/50'
                    : 'bg-slate-900 text-slate-400 border-slate-800'
                }`}
              >
                {lvl}
              </button>
            ))}
          </div>
        </div>

        <label className="flex items-center justify-between p-3.5 rounded-xl bg-slate-900/80 border border-slate-800 cursor-pointer">
          <div>
            <div className="text-xs font-bold text-white">Auto-Mute &amp; Ask Owner With Proofs</div>
            <div className="text-[11px] text-slate-400">Immediately restricts critical offenders and DMs proofs</div>
          </div>
          <input
            type="checkbox"
            checked={cfg.auto_mute_enabled}
            onChange={(e) => saveGroupSettings(cfg.strictness_level, e.target.checked)}
            className="w-4 h-4 accent-cyan-400"
          />
        </label>
      </div>

      <div className="glass-card rounded-2xl p-5 space-y-4">
        <div className="flex items-center gap-2 font-bold text-white text-sm">
          <ShieldCheck size={16} className="text-emerald-400" /> Owner-Approved Sentinel Admins
        </div>
        <p className="text-xs text-slate-400">Approved admins receive critical escalation proofs in private chat and can open this dashboard.</p>

        <form onSubmit={addAdmin} className="flex gap-2">
          <input
            value={newAdminId}
            onChange={(e) => setNewAdminId(e.target.value)}
            placeholder="Telegram User ID (e.g. 987654321)"
            className="flex-1 px-3 py-2 rounded-xl bg-slate-900 border border-slate-800 text-xs text-white focus:outline-none focus:border-cyan-500"
          />
          <button type="submit" className="px-4 py-2 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/30 text-cyan-300 border border-cyan-500/40 text-xs font-bold flex items-center gap-1.5">
            <UserPlus size={14} /> Approve
          </button>
        </form>

        <div className="space-y-2">
          {(cfg.approved_admins || []).length === 0 ? (
            <div className="text-xs text-slate-500">No additional admins approved yet.</div>
          ) : (
            cfg.approved_admins.map((a) => (
              <div key={a.id} className="p-3 rounded-xl bg-slate-900/70 border border-slate-800 flex items-center justify-between text-xs">
                <span className="text-slate-200 font-semibold">{a.full_name}</span>
                <span className="font-mono text-slate-400">{a.telegram_id}</span>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
