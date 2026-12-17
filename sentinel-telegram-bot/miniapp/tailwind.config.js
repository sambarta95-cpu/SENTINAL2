/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx,ts,tsx}'],
  theme: {
    extend: {
      colors: {
        obsidian: '#060913',
        panel: '#0c1222',
        cyber: '#38bdf8',
        neonGreen: '#10b981',
      },
      boxShadow: {
        glowCyan: '0 0 24px rgba(56, 189, 248, 0.16)',
        glowEmerald: '0 0 24px rgba(16, 185, 129, 0.18)',
        glowRed: '0 0 20px rgba(244, 63, 94, 0.22)',
      },
    },
  },
  plugins: [],
};
