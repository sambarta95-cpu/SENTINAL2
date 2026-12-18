import React, { useEffect, useState } from 'react';
import {
  Users,
  Eye,
  TrendingUp,
  ShieldAlert,
  AlertTriangle,
  ChevronRight,
  ChevronDown,
  ChevronUp,
  MessageSquare,
  Trophy,
  Upload,
  RefreshCw,
} from 'lucide-react';
import { Sparkline, RiskBadge } from './Sparkline';

export default function OverviewTab({ data, onNavigate }) {
  const { group, metrics, users_requiring_attention, escalations, health_trend } = data;
  const chatQuery = group?.id ? `chat_id=${group.id}` : '';

  const [today, setToday] = useState(null);
  const [todayExpanded, setTodayExpanded] = useState(false);
  const [activeTab, setActiveTab] = useState(null);
  const [tableRows, setTableRows] = useState([]);
  const [loadingTable, setLoadingTable] = useState(false);
  const [jsonFile, setJsonFile] = useState(null);
  const [repText, setRepText] = useState('');
  const [importStatus, setImportStatus] = useState('');
  const [importing, setImporting] = useState(false);

  const fetchToday = async () => {
    try {
      const res = await fetch(`/api/sentinel/today${chatQuery ? `?${chatQuery}` : ''}`);
      if (res.ok) setToday(await res.json());
    } catch {
      // ignore transient error
    }
  };

  useEffect(() => {
    fetchToday();
  }, [group?.id]);

  const openPanel = async (tab) => {
    if (activeTab === tab) {
      setActiveTab(null);
      return;
    }
    setActiveTab(tab);
    if (tab === 'import') return;

    setLoadingTable(true);
    try {
      const url =
        tab === 'approved'
          ? `/api/sentinel/approved${chatQuery ? `?${chatQuery}` : ''}`
          : `/api/sentinel/leaderboard?period=${tab}&limit=50${chatQuery ? `&${chatQuery}` : ''}`;
      const res = await fetch(url);
      if (res.ok) {
        const json = await res.json();
        setTableRows(json.rows || []);
      }
    } catch {
      setTableRows([]);
    } finally {
      setLoadingTable(false);
    }
  };

  const handleJsonImport = async () => {
    if (!jsonFile) {
      setImportStatus('Select Chats_2026-12-18.json first.');
      return;
    }
    setImporting(true);
    setImportStatus('Importing chat history into PostgreSQL...');
    try {
      const fd = new FormData();
      fd.append('file', jsonFile);
      const res = await fetch(`/api/sentinel/import-json${chatQuery ? `?${chatQuery}` : ''}`, {
        method: 'POST',
        body: fd,
      });
      const out = await res.json();
      if (res.ok) {
        setImportStatus(
          `Done! Imported ${out.members_imported} members (${out.current_month_messages_seeded} current-month msgs seeded).`
        );
        fetchToday();
      } else {
        setImportStatus(`Import error: ${out.detail || out.error || 'Failed'}`);
      }
    } catch (err) {
      setImportStatus(`Upload failed: ${err.message}`);
    } finally {
      setImporting(false);
    }
  };

  const handleRepImport = async () => {
    if (!repText.trim()) return;
    setImporting(true);
    setImportStatus('Importing legacy reputation...');
    try {
      const res = await fetch(`/api/sentinel/import-rep${chatQuery ? `?${chatQuery}` : ''}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ lines: repText }),
      });
      const out = await res.json();
      if (res.ok) {
        setImportStatus(`Updated rep for ${out.updated} members (unmatched: ${out.unmatched}).`);
      } else {
        setImportStatus(`Rep import failed: ${out.detail || 'Error'}`);
      }
    } catch (err) {
      setImportStatus(`Error: ${err.message}`);
    } finally {
      setImporting(false);
    }
  };

  const quickTabs = [
    { id: 'all', label: 'All-Time' },
    { id: 'daily', label: 'Daily' },
    { id: 'weekly', label: 'Weekly' },
    { id: 'monthly', label: 'Monthly' },
    { id: 'rep', label: 'Rep Board' },
    { id: 'approved', label: 'Approved' },
    { id: 'import', label: 'Import' },
  ];

  return (
    <div className="space-y-5">
      {/* Expandable Messages Counted Today Card */}
      <div className="glass-card rounded-2xl p-4 border border-cyan-500/25">
        <div
          className="flex items-center justify-between cursor-pointer select-none"
          onClick={() => setTodayExpanded((v) => !v)}
        >
          <div className="flex items-center gap-3">
            <div className="p-2.5 rounded-xl bg-cyan-500/15 text-cyan-400">
              <MessageSquare size={20} />
            </div>
            <div>
              <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">
                Messages Counted Today (Tap to {todayExpanded ? 'collapse' : 'expand'})
              </div>
              <div className="flex items-baseline gap-3 mt-0.5">
                <span className="text-2xl font-extrabold text-cyan-400">
                  {(today?.total_messages_today || 0).toLocaleString()}
                </span>
                <span className="text-xs text-slate-400">
                  Active Members: <b className="text-slate-200">{today?.active_members_today || 0}</b>
                </span>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <div className="text-right text-xs hidden sm:block">
              <div className="text-slate-400">
                Warns: <b className="text-amber-300">{today?.warns_today || 0}</b>
              </div>
              <div className="text-slate-400">
                Hate Speech: <b className="text-rose-400">{today?.hate_speech_today || 0}</b>
              </div>
            </div>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                fetchToday();
              }}
              className="p-1.5 rounded-lg bg-slate-800/80 text-slate-400 hover:text-cyan-300"
              title="Refresh today's stats"
            >
              <RefreshCw size={14} />
            </button>
            {todayExpanded ? (
              <ChevronUp size={18} className="text-slate-400" />
            ) : (
              <ChevronDown size={18} className="text-slate-400" />
            )}
          </div>
        </div>

        {todayExpanded && (
          <div className="mt-4 pt-4 border-t border-slate-800/80 space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div>
                <div className="text-[10px] uppercase tracking-wider text-slate-400 mb-1.5">Message Types</div>
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(today?.by_type || {}).length > 0 ? (
                    Object.entries(today.by_type).map(([k, v]) => (
                      <span
                        key={k}
                        className="px-2.5 py-1 rounded-full text-xs bg-cyan-500/10 border border-cyan-500/30 text-cyan-200"
                      >
                        {k}: <b>{v}</b>
                      </span>
                    ))
                  ) : (
                    <span className="text-xs text-slate-500">No messages recorded today yet</span>
                  )}
                </div>
              </div>

              <div>
                <div className="text-[10px] uppercase tracking-wider text-slate-400 mb-1.5">Languages Spoken</div>
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(today?.by_language || {}).length > 0 ? (
                    Object.entries(today.by_language).map(([k, v]) => (
                      <span
                        key={k}
                        className="px-2.5 py-1 rounded-full text-xs bg-indigo-500/15 border border-indigo-500/30 text-indigo-200"
                      >
                        {k}: <b>{v}</b>
                      </span>
                    ))
                  ) : (
                    <span className="text-xs text-slate-500">None</span>
                  )}
                </div>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="text-[10px] uppercase text-slate-500 border-b border-slate-800">
                    <th className="py-2 pr-2">Member</th>
                    <th className="py-2 pr-2">Msgs</th>
                    <th className="py-2 pr-2">Types (T/S/G/M)</th>
                    <th className="py-2 pr-2">Language</th>
                    <th className="py-2 text-right">Warn / Hate</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {(today?.members || []).map((m) => (
                    <tr key={m.user_id} className="hover:bg-slate-800/30">
                      <td className="py-2 pr-2 font-medium text-slate-200">{m.name}</td>
                      <td className="py-2 pr-2 font-bold text-cyan-300">{m.total}</td>
                      <td className="py-2 pr-2 font-mono text-slate-400">
                        {m.text_cnt}/{m.sticker_cnt}/{m.gif_cnt}/{m.media_cnt}
                      </td>
                      <td className="py-2 pr-2 text-slate-300">{m.primary_language}</td>
                      <td className="py-2 text-right">
                        <span className="text-amber-300">{m.warns}</span> /{' '}
                        <span className="text-rose-400">{m.hate_speech}</span>
                      </td>
                    </tr>
                  ))}
                  {(!today?.members || today.members.length === 0) && (
                    <tr>
                      <td colSpan={5} className="py-3 text-center text-slate-500">
                        No member activity logged today yet.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      {/* Main-Page Quick-Access Leaderboards, Approved List & Importer */}
      <div className="glass-card rounded-2xl p-4">
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-300">
            <Trophy size={14} className="text-cyan-400" />
            <span>Leaderboards, Whitelist &amp; Import</span>
          </div>
          {activeTab && (
            <button onClick={() => setActiveTab(null)} className="text-[11px] text-slate-400 hover:text-slate-200">
              Close
            </button>
          )}
        </div>

        <div className="flex flex-wrap gap-2">
          {quickTabs.map((t) => (
            <button
              key={t.id}
              onClick={() => openPanel(t.id)}
              className={`px-3 py-1.5 rounded-xl text-xs font-semibold transition border ${
                activeTab === t.id
                  ? 'bg-cyan-500/25 border-cyan-400 text-cyan-200'
                  : 'bg-slate-900/70 border-slate-800 text-slate-300 hover:border-cyan-500/40'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        {activeTab && activeTab !== 'import' && (
          <div className="mt-4 overflow-x-auto">
            {loadingTable ? (
              <div className="py-4 text-center text-xs text-slate-400">Loading table...</div>
            ) : activeTab === 'approved' ? (
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="text-[10px] uppercase text-slate-500 border-b border-slate-800">
                    <th className="py-2">User ID</th>
                    <th className="py-2">Member</th>
                    <th className="py-2">Username</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {tableRows.map((r) => (
                    <tr key={r.user_id}>
                      <td className="py-2 font-mono text-slate-400">{r.user_id}</td>
                      <td className="py-2 font-semibold text-slate-200">{r.name}</td>
                      <td className="py-2 text-cyan-300">{r.username ? `@${r.username}` : '-'}</td>
                    </tr>
                  ))}
                  {tableRows.length === 0 && (
                    <tr>
                      <td colSpan={3} className="py-4 text-center text-slate-500">
                        No approved users yet. Reply to a member with /approve in the group.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            ) : (
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="text-[10px] uppercase text-slate-500 border-b border-slate-800">
                    <th className="py-2">#</th>
                    <th className="py-2">Member</th>
                    <th className="py-2">Level</th>
                    <th className="py-2 text-right">{activeTab === 'rep' ? 'Rep' : 'Messages'}</th>
                    <th className="py-2 text-right">Total Rep</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {tableRows.map((r) => (
                    <tr key={r.user_id} className="hover:bg-slate-800/30">
                      <td className="py-2 font-mono font-bold text-cyan-400">{r.rank}</td>
                      <td className="py-2 font-semibold text-slate-100">{r.name}</td>
                      <td className="py-2 text-indigo-300 font-mono">LVL {r.level}</td>
                      <td className="py-2 text-right font-bold text-white">{Number(r.score || 0).toLocaleString()}</td>
                      <td className="py-2 text-right text-pink-300 font-mono">{r.rep || 0}</td>
                    </tr>
                  ))}
                  {tableRows.length === 0 && (
                    <tr>
                      <td colSpan={5} className="py-4 text-center text-slate-500">
                        No stats yet. Tap Import to upload Chats_2026-12-18.json.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            )}
          </div>
        )}

        {activeTab === 'import' && (
          <div className="mt-4 pt-4 border-t border-slate-800/80 space-y-4 text-xs">
            <div className="space-y-2">
              <div className="font-semibold text-slate-200 flex items-center gap-1.5">
                <Upload size={14} className="text-cyan-400" />
                1. Import Telegram Chat JSON (Chats_2026-12-18.json)
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="file"
                  accept=".json"
                  onChange={(e) => setJsonFile(e.target.files?.[0] || null)}
                  className="text-slate-300 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:bg-slate-800 file:text-cyan-300"
                />
                <button
                  disabled={importing}
                  onClick={handleJsonImport}
                  className="px-3.5 py-1.5 rounded-xl bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 text-white font-semibold"
                >
                  {importing ? 'Importing...' : 'Upload & Seed DB'}
                </button>
              </div>
            </div>

            <div className="space-y-2">
              <div className="font-semibold text-slate-200">
                2. Bulk Import Legacy Rep (one per line: <code>user_id_or_@username, rep</code>)
              </div>
              <textarea
                rows={4}
                value={repText}
                onChange={(e) => setRepText(e.target.value)}
                placeholder={'@raika, 13\n19425770, 5'}
                className="w-full rounded-xl bg-slate-950/80 border border-slate-800 p-2.5 text-slate-200 font-mono text-xs focus:outline-none focus:border-cyan-500"
              />
              <button
                disabled={importing}
                onClick={handleRepImport}
                className="px-3.5 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white font-semibold"
              >
                Import Rep Points
              </button>
            </div>

            {importStatus && <div className="text-cyan-300 font-medium">{importStatus}</div>}
          </div>
        )}
      </div>

      {/* Top 5 KPI Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
        {/* Community Health Card */}
        <div className="glass-card rounded-2xl p-4 sm:col-span-2 lg:col-span-1 flex flex-col justify-between shadow-glowEmerald">
          <div className="flex items-center justify-between text-xs text-slate-400 font-medium">
            <span>Community Health</span>
            <span className="w-2 h-2 rounded-full bg-emerald-400 shadow-[0_0_8px_#10b981]" />
          </div>
          <div className="mt-2 flex items-baseline gap-1">
            <span className="text-3xl font-extrabold text-emerald-400 tracking-tight">{group.health_score}</span>
            <span className="text-sm text-slate-500 font-semibold">/100</span>
          </div>
          <div className="text-[11px] text-rose-400 mt-0.5">
            {group.health_delta_week >= 0 ? `▲ +${group.health_delta_week}` : `▼ ${group.health_delta_week}`} pts this week
          </div>
          <div className="mt-3">
            <Sparkline data={health_trend} color="#10b981" area height={36} width={170} />
          </div>
        </div>

        {/* Users Monitored */}
        <div className="glass-card rounded-2xl p-4 flex flex-col justify-between">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Users Monitored</span>
            <div className="p-1.5 rounded-lg bg-indigo-500/15 text-indigo-400"><Users size={15} /></div>
          </div>
          <div className="text-3xl font-extrabold text-white mt-3">{metrics.users_monitored.toLocaleString()}</div>
          <div className="text-[11px] text-emerald-400 mt-1">▲ Active 24/7 telemetry</div>
        </div>

        {/* Watching */}
        <div className="glass-card rounded-2xl p-4 flex flex-col justify-between">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Watching</span>
            <div className="p-1.5 rounded-lg bg-amber-500/15 text-amber-400"><Eye size={15} /></div>
          </div>
          <div className="text-3xl font-extrabold text-white mt-3">{metrics.watching}</div>
          <div className="text-[11px] text-slate-400 mt-1">Low-level flags</div>
        </div>

        {/* Elevated */}
        <div className="glass-card rounded-2xl p-4 flex flex-col justify-between">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Elevated</span>
            <div className="p-1.5 rounded-lg bg-orange-500/15 text-orange-400"><TrendingUp size={15} /></div>
          </div>
          <div className="text-3xl font-extrabold text-white mt-3">{metrics.elevated}</div>
          <div className="text-[11px] text-slate-400 mt-1">Repeat warnings</div>
        </div>

        {/* Critical */}
        <div className="glass-card rounded-2xl p-4 flex flex-col justify-between">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Critical</span>
            <div className="p-1.5 rounded-lg bg-rose-500/15 text-rose-400"><ShieldAlert size={15} /></div>
          </div>
          <div className="text-3xl font-extrabold text-white mt-3">{metrics.critical}</div>
          <div className="text-[11px] text-rose-400 mt-1">Auto-muted &amp; escalated</div>
        </div>
      </div>

      {/* Main Split: Users Requiring Attention + Live Escalations */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        {/* Users Requiring Attention */}
        <div className="glass-card rounded-2xl p-5 xl:col-span-2">
          <div className="flex items-center justify-between mb-4">
            <div>
              <h2 className="text-base font-bold text-white">Users requiring attention</h2>
              <p className="text-xs text-slate-400">Sorted by dynamic AI risk score (high to low)</p>
            </div>
            <button onClick={() => onNavigate('users')} className="text-xs text-cyan-400 hover:text-cyan-300 font-medium">
              View all users →
            </button>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="text-[10px] uppercase tracking-wider text-slate-500 border-b border-slate-800/80">
                  <th className="pb-2.5">User</th>
                  <th className="pb-2.5">Risk</th>
                  <th className="pb-2.5 hidden sm:table-cell">Trend (7D)</th>
                  <th className="pb-2.5 hidden md:table-cell">Top Drivers</th>
                  <th className="pb-2.5 text-right">Score</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 text-sm">
                {users_requiring_attention.map((u) => (
                  <tr key={u.id} className="hover:bg-slate-800/30 transition-colors">
                    <td className="py-3 pr-3">
                      <div className="flex items-center gap-2.5">
                        <div className="w-8 h-8 rounded-full bg-gradient-to-br from-cyan-500/30 to-indigo-600/40 border border-cyan-400/30 flex items-center justify-center text-xs font-bold text-cyan-200">
                          {(u.username || 'U')[0].toUpperCase()}
                        </div>
                        <div>
                          <div className="font-semibold text-slate-100">@{u.username}</div>
                          <div className="text-[11px] text-slate-500">{u.total_messages} msgs · {u.warnings_count} warns</div>
                        </div>
                      </div>
                    </td>
                    <td className="py-3 pr-3"><RiskBadge tier={u.risk_tier} /></td>
                    <td className="py-3 pr-3 hidden sm:table-cell">
                      <Sparkline
                        data={u.trend_7d}
                        color={u.risk_tier === 'BANNED' || u.risk_tier === 'CRITICAL' ? '#f43f5e' : '#f59e0b'}
                        height={24}
                        width={76}
                      />
                    </td>
                    <td className="py-3 pr-3 hidden md:table-cell">
                      <div className="space-y-0.5 text-[11px] text-slate-400">
                        {(u.top_drivers || []).slice(0, 2).map((d, idx) => (
                          <div key={idx} className="flex items-center justify-between gap-3">
                            <span className="truncate">• {d.label}</span>
                            <span className="text-cyan-400 font-mono">{d.delta}</span>
                          </div>
                        ))}
                      </div>
                    </td>
                    <td className="py-3 text-right font-mono font-bold text-slate-100">
                      {u.risk_score.toFixed(2)} <ChevronRight size={14} className="inline text-slate-500" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {/* Escalations Feed */}
        <div className="glass-card rounded-2xl p-5 flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between mb-4">
              <div>
                <h2 className="text-base font-bold text-white">Escalations</h2>
                <p className="text-xs text-slate-400">Recent state changes &amp; proofs</p>
              </div>
              <button onClick={() => onNavigate('escalations')} className="text-xs text-cyan-400 hover:text-cyan-300">
                View all
              </button>
            </div>

            <div className="space-y-3">
              {escalations.slice(0, 4).map((e) => (
                <div key={e.id} className="p-3.5 rounded-xl bg-slate-900/70 border border-slate-800/90 hover:border-cyan-500/30 transition">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <AlertTriangle size={14} className={e.status === 'PENDING' ? 'text-amber-400' : 'text-rose-400'} />
                      <span className="text-xs font-bold text-slate-100">{e.title}</span>
                    </div>
                    <span className={`text-[10px] px-2 py-0.5 rounded font-semibold ${e.status === 'PENDING' ? 'bg-amber-500/20 text-amber-300' : 'bg-slate-800 text-slate-400'}`}>
                      {e.status}
                    </span>
                  </div>
                  <p className="text-xs text-slate-400 mt-1.5">{e.description}</p>
                  <button
                    onClick={() => onNavigate('escalations')}
                    className="mt-2.5 text-[11px] font-semibold text-cyan-400 hover:text-cyan-300"
                  >
                    Review proof →
                  </button>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
