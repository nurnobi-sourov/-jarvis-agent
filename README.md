# Jarvis — Personal AI Agent

Your own Jarvis, running in the cloud 24/7 — not on your PC.

- 🎙️ **Voice**: tap Jarvis — a floating animated avatar who blinks, follows
  your cursor with her eyes, and lip-syncs while she talks. Gemini Live
  native voice, interruptible
  mid-sentence, in **বাংলা or English** (Auto matches you; switch anytime by
  saying *"English এ কথা বলো"* / *"বাংলায় বলো"*, or use the language buttons).
- 🖥️ **Screen sharing**: tap **Share screen / স্ক্রিন দেখান** and Jarvis can
  see your screen during a voice session and guide you step by step when
  you're stuck (see "Screen sharing" below).
- 🌐 **Opens pages for you**: say *"YouTube open করো"* and Jarvis opens it
  in your browser (or shows a big tappable card if the pop-up is blocked).
- 💬 **Text chat** with tools: to-dos, news, web pages, notes, time.
- ✅ **To-do list**, 📰 **Bangladesh + world news** (free RSS, no key needed).
- 🧠 **Memory like Muse**: Jarvis proactively remembers your preferences,
  decisions, people and ongoing projects across conversations, and greets
  you with that context (see "Memory" below). Plus markdown second-brain
  notes on the server.
- 🔐 Password-protected dashboard. API keys live only on the server.
- 💸 **Free to run**: Oracle Cloud Always Free VM + Gemini free-tier key.

Built from scratch (FastAPI + SQLite + vanilla JS). Inspired by the idea of a
Gemini Live voice assistant; no third-party Jarvis code is included.

## Quick start (local test)

```bash
cp .env.example .env        # set JARVIS_PASSWORD, add GEMINI_API_KEY if you have one
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
set -a; . ./.env; set +a
uvicorn app.main:app --host 0.0.0.0 --port 8000
# open http://localhost:8000
```

No API key yet? The dashboard, to-dos and news still work. Chat and voice
show setup instructions instead of crashing.

> **Microphone note:** browsers only allow mic access on **HTTPS** or
> `localhost`. That is why the Oracle setup below includes Caddy for
> automatic HTTPS.

## Get your free keys

### Gemini (voice + default text brain) — one key is enough
1. Go to [Google AI Studio](https://aistudio.google.com) and sign in.
2. **Get API key → Create API key** (no card needed for the free tier).
3. Put it in `.env` as `GEMINI_API_KEY=...`. Never paste it into the dashboard
   or commit it to Git.

Free-tier limits (checked Dec 2026): Gemini Live free tier is capped by
tokens/minute (65,000 TPM); audio sessions run ~15 minutes without context
compression (~10 min per connection) — Jarvis enables compression + session
resumption to stretch this. Exact limits for your project are shown in
AI Studio. **Test Bengali voice quality with your own key** — `bn-BD` is a
supported Live language code and Jarvis wires it when you pick বাংলা, but
real-world quality/accent is something only your ears can judge.

### OpenRouter (optional alternative text brain)
1. Sign up at [openrouter.ai](https://openrouter.ai), create a key.
2. Set `LLM_API_KEY=...`, then in dashboard Settings pick
   **OpenRouter — Free models router** (`openrouter/free` picks a free,
   tool-capable model). Free models are rate-limited (about 50 requests/day
   on a fresh account) and the catalog changes — check
   openrouter.ai/collections/free-models if a model stops working.

## Deploy on Oracle Cloud Always Free (recommended home)

Always-on VM, no sleep. You need a card for identity verification; stay
inside Always Free shapes and it costs $0.

1. **Create the account** at oracle.com/cloud/free. Choose your home region
   carefully (Always Free resources live there; pick one near you, e.g.
   Mumbai/Singapore — capacity varies, retry if "out of host capacity").
2. **Create a VM**: Compute → Instances → Create.
   - Image: **Ubuntu 24.04** (ARM build).
   - Shape: **VM.Standard.A1.Flex**, 2 OCPU / 12 GB (the Always Free ARM
     allowance; do not exceed it or you may be billed).
   - Add your SSH public key. Note the public IP.
3. **Open ports in Oracle**: your VCN → Security List → add ingress rules
   for TCP **80** and **443** from `0.0.0.0/0`. (SSH 22 is usually open;
   restrict it to your IP if you can.)
4. **Get a domain** (needed for HTTPS + mic): any domain you own, or a free
   subdomain from [duckdns.org](https://www.duckdns.org). Point its A record
   at the VM's public IP.
5. **Install Docker** on the VM:
   ```bash
   ssh ubuntu@YOUR_VM_IP
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker $USER   # log out and back in
   ```
   Also open the VM's own firewall if enabled:
   `sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT` and same for 443
   (or use `ufw allow 80,443/tcp` if ufw is active).
6. **Deploy Jarvis**:
   ```bash
   git clone <your-repo-url> jarvis && cd jarvis
   cp .env.example .env
   nano .env   # JARVIS_PASSWORD, GEMINI_API_KEY, COOKIE_SECURE=true,
               # JARVIS_DOMAIN=your.domain.example
   docker compose up -d --build
   ```
   Caddy fetches a free Let's Encrypt certificate automatically.
7. Open `https://your.domain.example`, log in, tap the orb, talk. 🎉

**Oracle catches to know:** free ARM capacity often runs out (retry, or try
another availability domain/region at signup); Oracle may reclaim instances
that look idle for 7 days (a dashboard you actually use + the Caddy/Jarvis
containers normally keep it alive — check in occasionally); never resize
beyond Always Free shapes without checking billing.

## Deploy on Render free (prototype fallback)

1. Push this repo to GitHub, then Render → New → Web Service → connect repo.
2. Runtime: **Docker**. Instance: **Free**.
3. Environment: `JARVIS_PASSWORD`, `GEMINI_API_KEY`, `COOKIE_SECURE=true`.
   (Render gives HTTPS automatically, so the mic works.)
4. Deploy, open the `*.onrender.com` URL.

Catches: free services sleep after ~15 idle minutes (first visit waits
~1 minute) and have **no persistent disk** — to-dos/notes/chat reset on
restart (long-term memory survives: it lives in your browser, see below).
Good for testing, not as Jarvis's permanent home. That's what the
Oracle VM is for.

## Screen sharing (Jarvis sees your screen)

No install needed — it uses your browser's built-in screen capture:

1. Open the dashboard and tap the orb to start a voice session
   (or share first, then tap the orb — either order works).
2. Tap **🖥️ Share screen / স্ক্রিন দেখান** under the orb and pick the
   screen/window/tab to share in the browser's picker.
3. A small preview + "Screen sharing ON" indicator appear, so you always
   know Jarvis can see. Now just talk: *"এখানে আটকে গেছি, কি করবো?"* —
   Jarvis sees ~1 frame/second (max 1280px wide JPEG) and guides you
   step by step in বাংলা/English, referencing what's on screen.
4. Tap **🛑 Stop sharing** (or the browser's own "Stop sharing") anytime;
   Jarvis is told it can no longer see.

Notes: works best in desktop Chrome/Edge over HTTPS. Frames go
browser → your Jarvis server → Gemini Live (`realtimeInput.video`);
nothing is stored. Free-tier quota applies — video frames use more tokens
than audio alone, so share when you need help, not all day. Jarvis can
*see and guide*, and open web pages for you, but it cannot move your
cursor, click, type, or open desktop apps — that needs a future local
companion app running on your PC (not in this phase).

## Avatar

The dashboard centrepiece is a hand-built SVG/CSS avatar — no external
images or CDN, so she works on any free host and offline. She floats and
blinks when idle, her eyes follow your mouse/finger, she glows attentively
while listening, her mouth animates while she speaks, and her halo spins
while a tool is working. Tap her to start/stop a voice session.

## Memory (Jarvis remembers you)

Jarvis saves important things across conversations — preferences,
decisions, people, ongoing projects — via the `remember` tool, both by
voice and text, and proactively when you share something worth keeping
(say *"মনে রাখো…"* / *"remember this…"* anytime). Saved memories are
injected into every new voice/text session, so she greets you with
context and applies your preferences without being asked again.

Where memory lives: **your browser's localStorage** is the durable copy,
because free hosting (Render) has no persistent disk and server data
resets on restart. Each session the dashboard sends the memories to the
server, which sanitizes/caps them (max 100 entries) and puts them in the
prompt; new memories Jarvis saves are sent back to the browser to store.
The server also mirrors them into the second-brain notes as a secondary
copy. Memory is therefore **per browser/device** — use the dashboard's
**💭 Jarvis memory** panel to view, teach, delete, **Export** (JSON
download) / **Copy**, and **Import** on another device. Passwords and
API keys are never saved as memories.

## Settings (in the dashboard)

- **Language**: Auto / বাংলা / English — applies to voice (next session) and
  text chat. In Auto, Jarvis matches you and switches on request.
- **Voice**: any Gemini prebuilt voice name (Kore, Aoede, Puck, …).
- **Live model**: default `gemini-4-live`.
- **Text provider/model**: Gemini free (default), OpenRouter free, OpenAI
  (paid), or any OpenAI-compatible custom endpoint.
- Keys are **never** entered in the dashboard — env vars only.

## Architecture

```
Browser (dashboard, mic PCM16 16kHz, optional screen-share JPEG ~1fps)
   │  HTTPS + WebSocket (session cookie)
   ▼
FastAPI server (this repo, on your Oracle VM)
   ├─ /ws/voice ──proxy──► Gemini Live API (voice, tools, interruption)
   ├─ /api/chat ─────────► OpenAI-compatible LLM (Gemini/OpenRouter/…)
   ├─ SQLite: to-dos, chat history, settings
   ├─ data/notes/*.md: second-brain notes (memory mirror)
   ├─ Browser localStorage: long-term memory (durable copy, sent per session)
   └─ RSS: Bangladesh + world news
Caddy in front for HTTPS (docker-compose).
```

Voice details: browser streams raw PCM16 16 kHz; Gemini replies PCM16
24 kHz; the server proxies both ways so the key never reaches the browser,
executes tool calls server-side, and reconnects with session resumption
when Google rotates the connection.

Stack choice: Python + FastAPI + SQLite + one vanilla-JS page — tiny,
reliable on a small free VM, no build step, easy to hack on.

## Security notes

- Strong `JARVIS_PASSWORD`; set `JARVIS_SESSION_SECRET` to a long random value.
- Keep `.env` out of Git (already in `.gitignore`). Rotate keys if leaked.
- No shell/command tool exists in v1, on purpose. Web-fetch tool blocks
  private/local addresses. Destructive actions: Jarvis is instructed to ask
  first.
- Free-tier Gemini data may be used by Google to improve products; don't
  tell free-tier Jarvis secrets you wouldn't tell Google.
- Back up the `jarvis-data` Docker volume (your to-dos + second brain).

## Known limits / next steps

- Voice quality (especially Bengali) and free quotas depend on Google's
  free tier — test with your key; a paid tier raises limits.
- No wake word ("Hey Jarvis"). Jarvis can see your screen when you share
  it and can open web pages in your browser, but it cannot move your PC's
  cursor, click/type, or open desktop apps — that needs a local companion
  app on your PC, planned as a later phase.
- Ideas: reminders/scheduled briefings, Telegram/WhatsApp access, calendar
  and email tools, more voices, Bengali news summarization tuning.

## Repo hygiene

Suggested repo name: **`jarvis-agent`** (or `my-jarvis`). The tree contains
no secrets and no personal data — `.env`, the database and notes are
gitignored. A **public** repo is fine; keep it **private** if you prefer,
since your deployment domain/password habits are yours alone. Either way,
never commit a real `.env`.
