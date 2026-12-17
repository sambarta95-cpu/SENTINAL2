const getInitData = () => window.Telegram?.WebApp?.initData || '';

export async function apiFetch(path, options = {}) {
  const headers = {
    'Content-Type': 'application/json',
    'X-Telegram-Init-Data': getInitData(),
    ...(options.headers || {}),
  };
  const res = await fetch(path, { ...options, headers });
  if (!res.ok) {
    throw new Error(`API ${res.status}`);
  }
  return res.json();
}

// Rich fallback preview data if opened in a browser before connecting a live group
export const DEMO_OVERVIEW = {
  group: {
    id: -1001234567890,
    title: 'Sentinel HQ Community',
    username: 'sentinel_dev_hq',
    health_score: 95,
    health_delta_week: -1,
    strictness_level: 'balanced',
    auto_mute_enabled: true,
  },
  metrics: {
    users_monitored: 1542,
    watching: 3,
    elevated: 1,
    critical: 0,
    banned: 2,
  },
  health_trend: [97, 96.8, 96.2, 95.9, 95.5, 95.2, 95],
  pending_escalations_count: 2,
  users_requiring_attention: [
    {
      id: 1,
      telegram_id: 9001,
      username: 'BannedUser',
      full_name: 'BannedUser',
      risk_tier: 'BANNED',
      risk_score: 0.92,
      trend_7d: [0.22, 0.35, 0.54, 0.72, 0.85, 0.92],
      top_drivers: [
        { label: 'Time signature', delta: '+0.06' },
        { label: 'Vocabulary fingerprint', delta: '+0.03' },
      ],
      warnings_count: 3,
      total_messages: 84,
    },
    {
      id: 2,
      telegram_id: 9002,
      username: 'Spam_Sandbox',
      full_name: 'Spam_Sandbox',
      risk_tier: 'WATCHING',
      risk_score: 0.31,
      trend_7d: [0.12, 0.14, 0.18, 0.24, 0.29, 0.31],
      top_drivers: [
        { label: 'Time signature', delta: '+0.06' },
        { label: 'Vocabulary fingerprint', delta: '+0.03' },
      ],
      warnings_count: 1,
      total_messages: 41,
    },
    {
      id: 3,
      telegram_id: 9003,
      username: 'RagebaitGuy',
      full_name: 'RagebaitGuy',
      risk_tier: 'WATCHING',
      risk_score: 0.30,
      trend_7d: [0.10, 0.15, 0.25, 0.21, 0.28, 0.30],
      top_drivers: [
        { label: 'Hinglish Abuse Signal', delta: '+0.06' },
        { label: 'Vocabulary fingerprint', delta: '+0.03' },
      ],
      warnings_count: 1,
      total_messages: 63,
    },
  ],
  escalations: [
    {
      id: 101,
      username: 'AltAccount_99',
      event_type: 'BAN_EVADER',
      title: 'Potential ban evader detected',
      description: '87% fingerprint similarity with @BannedUser',
      proof_message: 'Bhai new id se aa gaya hu, group link bhejo',
      violation_category: 'ban_evasion',
      risk_score: 0.87,
      status: 'PENDING',
      created_at: new Date().toISOString(),
    },
    {
      id: 102,
      username: 'BannedUser',
      event_type: 'CRITICAL_MUTE',
      title: '@BannedUser entered BANNED',
      description: 'Removal rate +0.33 · Posting velocity +0.09',
      proof_message: '[Deleted critical violation message]',
      violation_category: 'hate_speech',
      risk_score: 0.92,
      status: 'APPROVED_BAN',
      created_at: new Date().toISOString(),
    },
  ],
};
