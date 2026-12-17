# 🛡️ Sentinel — AI-Powered Telegram Super Bot & Futuristic Mini App

Sentinel is a high-scale (engineered for **1,500 to 30,000+ members**) Telegram group moderation, analytics, and AI automation super-bot with a **cyber-glassmorphism Telegram Mini App** dashboard.

## ✨ Core Features

1. **24/7 Multilingual AI Moderation (Hindi, English, Hinglish)**
   - Two-stage pipeline: sub-millisecond local heuristics (spam velocity, slurs, suspicious links) + deep contextual AI evaluation with concurrency limiting.
   - Detects abusive language, hate speech (racism/gender abuse), and illegal 18+ promotion.
   - **Mute-First Escalation Flow**: Immediately mutes critical offenders and sends a **Proof Dossier** (offending message, risk score, drivers, user history) to the **Owner** and **Approved Admins** in private chat with one-tap `[🔨 Approve Ban]`, `[🔇 Keep Muted]`, and `[✅ Unmute & Dismiss]` buttons.
2. **Ban Evader & Behavioral Fingerprinting**
   - Tracks posting velocity, active hour time-signatures, and vocabulary fingerprints to flag suspected alt accounts of banned users.
3. **Futuristic Telegram Mini App Dashboard**
   - Real-time Community Health score (0–100), Users Monitored, Watching / Elevated / Critical / Banned tiers, 7-day risk trend sparklines, Escalations queue, Ban Evader review, and Approved Admin controls.
4. **Owner AI Analyst (Private Chat)**
   - Talk naturally with Sentinel in private chat (Hindi, English, or Hinglish) for respectful, data-backed breakdowns of group health, member behavior, and recent incidents.
5. **Conversational AI Feature & Bot Builder (`/build`)**
   - Tell Sentinel what you want in Hindi, English, or Hinglish (e.g., *"pin a random message every 2 hours"*).
   - Sentinel discusses requirements with you first, then lets you choose:
     - **⚡ Integrate into Sentinel**: Activates a live scheduled/triggered automation inside Sentinel immediately.
     - **📦 Generate Standalone Bot (.zip)**: Codes a complete, separate Python Telegram bot and sends you a ready-to-run `.zip` file right in Telegram.
6. **Pluggable AI Architecture (Gemini Now → Claude Later)**
   - Uses the official `google-genai` SDK by default.
   - Upgrade to Anthropic Claude anytime by setting `AI_PROVIDER=claude` and adding `CLAUDE_API_KEY`.

---

## 🚀 Deploy to Railway (Hobby Plan) in 5 Minutes

1. **Push this folder to a GitHub repository.**
2. **Create a Bot on Telegram**:
   - Message `@BotFather` → `/newbot` → copy `BOT_TOKEN`.
   - Disable Group Privacy so Sentinel can monitor all messages: `@BotFather` → `/mybots` → select Sentinel → **Bot Settings** → **Group Privacy** → **Turn off**.
   - Get your numeric Telegram ID from `@userinfobot` (`OWNER_ID`).
3. **Create a Project on Railway**:
   - Click **New Project** → **Deploy from GitHub repo** → select your Sentinel repo.
   - Click **+ New** → **Database** → **Add PostgreSQL** (Railway automatically sets `DATABASE_URL`).
4. **Set Environment Variables** in your Sentinel service on Railway:
   - `BOT_TOKEN`: Your BotFather token
   - `OWNER_ID`: Your numeric Telegram ID
   - `GEMINI_API_KEY`: Your Google AI Studio API key
   - `AI_PROVIDER`: `gemini`
   - `GEMINI_MODEL`: `gemini-3.8-flash`
5. **Generate Public Domain & Link Mini App**:
   - In Railway Service → **Settings** → **Networking** → **Generate Domain** (e.g., `https://sentinel-bot.up.railway.app`).
   - Add `WEBAPP_URL=https://sentinel-bot.up.railway.app` to your Railway environment variables.
   - *(Optional)* In `@BotFather` → `/setmenubutton` → set your `WEBAPP_URL` as the Mini App menu button.
6. **Add Sentinel to your Group** and make it an **Admin** (with Delete Messages, Restrict Members, Ban Users, Pin Messages permissions).

---

## 🛠️ Commands (Owner & Approved Admins in Private Chat)

| Command | Description |
| :--- | :--- |
| `/start` or `/dashboard` | Open the futuristic Sentinel Mini App dashboard |
| `/health` | Instant AI-generated Group Health & risk summary |
| `/build` | Launch the Conversational AI Feature / Bot Builder |
| `/plugins` | View and toggle active AI-built automations |
| `/approve_admin <user_id>` | *(Owner only)* Grant an admin access to Sentinel alerts & Mini App |
| `/revoke_admin <user_id>` | *(Owner only)* Revoke an admin's Sentinel access |
| `/admins` | List all Owner-approved Sentinel admins |
| *(Any normal message)* | Chat directly with Sentinel's AI Owner Analyst about your group |
