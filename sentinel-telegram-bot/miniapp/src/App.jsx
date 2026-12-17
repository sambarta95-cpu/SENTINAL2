import React, { useEffect, useState } from 'react';
import {
  Shield,
  LayoutGrid,
  Users,
  BellRing,
  Fingerprint,
  BarChart3,
  Settings,
  RefreshCw,
} from 'lucide-react';
import { apiFetch, DEMO_OVERVIEW } from './api';
import OverviewTab from './components/OverviewTab';
import UsersTab from './components/UsersTab';
import EscalationsTab from './components/EscalationsTab';
import BanEvadersTab from './components/BanEvadersTab';
import CommunityTab from './components/CommunityTab';
import SettingsTab from './components/SettingsTab';

const NAV_ITEMS = [
  { id: 'overview', label: 'Overview', icon: LayoutGrid },
  { id: 'users', label: 'Users', icon: Users },
  { id: 'escalations', label: 'Escalations', icon: BellRing },
  { id: 'evaders', label: 'Ban evaders', icon: Fingerprint },
  { id: 'community', label: 'Community', icon: BarChart3 },
  { id: 'settings', label: 'Settings', icon: Settings },
];

export default function App() {
  const [tab, setTab] = useState('overview');
  const [overview, setOverview] = useState(DEMO_OVERVIEW);
  const [loading, setLoading] = useState(false);
  const [lastUpdated, setLastUpdated] = useState('just now');

  const fetchOverview = async () => {
    setLoading(true);
    try {
      const data = await apiFetch('/api/overview');
      setOverview(data);
      setLastUpdated(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));
    } catch {
      // Keeps DEMO_OVERVIEW when previewing outside Telegram
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchOverview();
  }, []);

  const currentNav = NAV_ITEMS.find((n) => n.id === tab);

  return (
    <div className="min-h-screen flex flex-col md:flex-row text-slate-100 pb-20 md:pb-0">
      {/* Futuristic Left Sidebar (Desktop/Tablet) */}
      <aside className="hidden md:flex md:w-64 flex-col justify-between border-r border-slate-800/80 bg-[#080d1a]/90 backdrop-blur-xl p-4 shrink-0">
        <div>
          <div className="flex items-center gap-2.5 px-2 py-2 mb-6">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-cyan-500 to-indigo-600 flex items-center justify-center shadow-glowCyan">
              <Shield size={19} className="text-white" />
            </div>
            <div>
              <div className="flex items-center gap-1.5">
                <span className="font-extrabold tracking-tight text-white text-base">Sentinel</span>
                <span className="w-2 h-2 rounded-full bg-cyan-400 animate-pulse" />
              </div>
              <div className="text-[10px] uppercase tracking-widest text-slate-400">AI Super Bot</div>
            </div>
          </div>

          <nav className="space-y-1">
            {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
              const active = tab === id;
              return (
                <button
                  key={id}
                  onClick={() => setTab(id)}
                  className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-xs font-semibold transition ${
                    active
                      ? 'bg-cyan-500/15 text-cyan-300 border border-cyan-500/30 shadow-glowCyan'
                      : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <Icon size={16} />
                    {label}
                  </span>
                  {id === 'escalations' && overview.pending_escalations_count > 0 && (
                    <span className="px-2 py-0.5 text-[10px] font-bold rounded-full bg-cyan-500 text-slate-950">
                      {overview.pending_escalations_count}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>
        </div>

        {/* System Operational Card */}
        <div className="p-3.5 rounded-xl bg-emerald-500/5 border border-emerald-500/20">
          <div className="flex items-center gap-2 text-xs font-bold text-emerald-400">
            <span className="w-2 h-2 rounded-full bg-emerald-400 animate-ping" />
            System operational
          </div>
          <p className="text-[11px] text-slate-400 mt-1">All 24/7 AI monitors running normally</p>
        </div>
      </aside>

      {/* Main Content Area */}
      <main className="flex-1 p-4 sm:p-6 lg:p-8 max-w-7xl mx-auto w-full">
        {/* Top Header */}
        <header className="flex flex-wrap items-center justify-between gap-3 mb-6">
          <div>
            <h1 className="text-xl sm:text-2xl font-extrabold tracking-tight text-white">
              {currentNav?.label || 'Overview'}
            </h1>
            <p className="text-xs text-slate-400">Real-time community &amp; AI risk telemetry</p>
          </div>

          <div className="flex items-center gap-2.5">
            <div className="px-3 py-1.5 rounded-full bg-slate-900/90 border border-slate-800 text-xs font-semibold text-slate-200 flex items-center gap-2">
              <span className="w-2 h-2 rounded-full bg-emerald-400" />
              {overview.group.username ? `@${overview.group.username}` : overview.group.title}
            </div>
            <button
              onClick={fetchOverview}
              className="px-3 py-1.5 rounded-full bg-slate-900/90 hover:bg-slate-800 border border-slate-800 text-xs text-slate-400 flex items-center gap-1.5 transition"
            >
              <RefreshCw size={12} className={loading ? 'animate-spin text-cyan-400' : ''} />
              <span className="hidden sm:inline">Updated {lastUpdated}</span>
            </button>
          </div>
        </header>

        {tab === 'overview' && <OverviewTab data={overview} onNavigate={setTab} />}
        {tab === 'users' && <UsersTab fallbackUsers={overview.users_requiring_attention} />}
        {tab === 'escalations' && <EscalationsTab fallbackEscalations={overview.escalations} />}
        {tab === 'evaders' && <BanEvadersTab />}
        {tab === 'community' && <CommunityTab />}
        {tab === 'settings' && <SettingsTab />}
      </main>

      {/* Mobile Bottom Navigation Dock (Telegram Mobile WebApp) */}
      <nav className="md:hidden fixed bottom-0 inset-x-0 z-40 bg-[#080d1a]/95 backdrop-blur-xl border-t border-slate-800 flex justify-around py-2 px-1">
        {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
          const active = tab === id;
          return (
            <button
              key={id}
              onClick={() => setTab(id)}
              className={`flex flex-col items-center gap-0.5 px-2 py-1 rounded-lg text-[10px] font-semibold ${
                active ? 'text-cyan-400' : 'text-slate-500'
              }`}
            >
              <Icon size={17} />
              <span>{label.split(' ')[0]}</span>
            </button>
          );
        })}
      </nav>
    </div>
  );
}
