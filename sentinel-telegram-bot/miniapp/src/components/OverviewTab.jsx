import React from 'react';
import { Users, Eye, TrendingUp, ShieldAlert, AlertTriangle, ChevronRight } from 'lucide-react';
import { Sparkline, RiskBadge } from './Sparkline';

export default function OverviewTab({ data, onNavigate }) {
  const { group, metrics, users_requiring_attention, escalations, health_trend } = data;

  return (
    <div className="space-y-5">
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
