# Ten Sankalps · दस संकल्प

A small habit app for ten personal resolutions: tick them off each day on a ten-petal flower, keep a diary, log daily expenses, note what you read, practised and learned, and watch your streaks grow. English first, with a Hindi switch.

![Design mockup](docs/mockup.png)

## What's inside

```
backend/    FastAPI app: Google sign-in, SQLite/SQL database, REST API, tests
frontend/   The web app (one HTML file plus the artwork), served by the backend
docs/       The design mockup the UI is built from
```

The ten sankalps:

1. Keep a daily diary
2. Write down expenses every day
3. Travel to free the mind
4. Read a few pages of wisdom literature (tracks pages)
5. Add or cut one food each month (monthly add/cut plan)
6. Learn about the world
7. Master a physical sport (tracks minutes)
8. Develop a special art (tracks minutes)
9. Care for nature and living beings
10. Help needy children grow

Beyond the ten-sankalp basics:

- **Voice log** (mic button on every screen): speak (browser speech input, English or Hindi) or paste text from a dictation app such as Wispr. The server turns it into check-ins, pages/minutes, expenses, diary text and wisdom lines. You review and edit everything before it is saved.
- **More** page: a daily wisdom line, AI **reflection** on your week or month, **monthly recap** (food added/cut vs last month, travel and giving tallies, pages read), **wisdom journal** (a line from your reading; it resurfaces as the daily line), a weekly **streak shield**, a **year-in-review** share card (PNG), **reminders**, a **flower theme** (classic gold by default, or seasonal), and **AI tools**.
- **MCP server** at `/api/mcp` so Claude and other AI tools can read progress and log check-ins, expenses, diary and wisdom lines as you.
- **Responsive and installable**: phone column as in the mockup, a side rail and two-column Today on desktop and tablet, and a PWA you can add to your home screen (works offline for the shell; your data always comes from the server).

Screens: **Today** (flower, streak, the ten sankalps with notes), **Diary**, **Expenses** (monthly total and categories), **Notes** (everything logged, filterable) and **Progress** (30-day grid, streaks, backup and restore, sign out).

## Run it locally

Needs Python 3.11 or newer.

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # then fill in GOOGLE_CLIENT_ID and SECRET_KEY
set -a && source .env && set +a
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000. The API docs are at http://localhost:8000/api/docs.

To try it before setting up Google, start it with `ALLOW_DEV_LOGIN=1`: the sign-in screen then also shows an email-only developer form. Keep it off anywhere real.

## Set up Google sign-in

The app uses [Google Identity Services](https://developers.google.com/identity/gsi/web/guides/overview): the browser shows the "Sign in with Google" button, gets an ID token from Google, and the backend verifies that token and sets its own HttpOnly session cookie. Only the **client ID** is needed; there is no client secret or redirect URL in this flow.

1. Open [Google Cloud Console → APIs & Services → Credentials](https://console.cloud.google.com/apis/credentials) and pick or create a project.
2. If asked, configure the OAuth consent screen (External, app name "Ten Sankalps", your email). While it's in Testing mode, add yourself as a test user.
3. **Create credentials → OAuth client ID → Web application.**
4. Under **Authorized JavaScript origins** add `http://localhost:8000` and `http://localhost` for local use, plus your real `https://` domain when you deploy.
5. Copy the client ID into `GOOGLE_CLIENT_ID` in `backend/.env` and restart.

## Configuration

| Variable | Default | What it does |
|---|---|---|
| `GOOGLE_CLIENT_ID` | (empty) | OAuth Web client ID. Without it the Google button is hidden. |
| `SECRET_KEY` | `dev-only-change-me` | Signs session cookies. Set a long random value in production. |
| `DATABASE_URL` | `sqlite:///backend/sankalp.db` | Any SQLAlchemy URL. Plain `postgres://…` URLs from hosted Postgres are accepted as they are. `POSTGRES_URL` also works. |
| `COOKIE_SECURE` | `0` (`1` on Vercel) | Set to `1` when served over HTTPS. |
| `ALLOW_DEV_LOGIN` | `0` | Email-only sign-in for local development. |
| `SESSION_DAYS` | `30` | How long a sign-in lasts. |
| `ANTHROPIC_API_KEY` | (empty) | Turns on the AI for voice parsing and reflections. Without it, simple built-in rules are used and everything still works. |
| `LLM_MODEL` | `claude-haiku-5-5` | Which Claude model to call. |
| `LLM_DAILY_LIMIT` | `60` | AI calls per user per day (counted per server process, a soft guard against runaway cost). |
| `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` | (empty) | Web Push reminders. Generate with `python -m scripts.gen_vapid`. |
| `CRON_SECRET` | (empty) | Protects `/api/cron/reminders`. Same value as the GitHub Actions secret. |
| `RESEND_API_KEY`, `EMAIL_FROM` | (empty) | Optional email fallback for reminders (via Resend). |
| `PUBLIC_URL` | derived | Public address, only needed behind a custom proxy (used in OAuth links). |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | (empty) | Turns on paid plans. Until all three are set, nothing is gated. |
| `RAZORPAY_PLAN_MONTHLY`, `RAZORPAY_PLAN_YEARLY` | (empty) | Plan ids from `python -m scripts.razorpay_setup`. |
| `PRICE_MONTHLY`, `PRICE_YEARLY`, `PRICE_LIFETIME` | `149`, `999`, `2999` | Rupees, shown in the app (monthly and yearly must match the Razorpay plans). |
| `FREE_AI_DAILY` | `3` | AI readings per day on the free plan. |
| `PRO_EMAILS` | (empty) | Comma-separated emails that always have Pro (you, testers, friends). |
| `FRONTEND_DIR` | `../frontend` | Where the static frontend lives. |

Tables are created on startup, and new tables are added to an existing database automatically. Existing tables are never altered: there are no migrations yet, so add Alembic before changing a table that holds real data.

## Deploy to Vercel

Step-by-step checklist (database, Google, env vars, reminders, Claude.ai): [docs/DEPLOY.md](docs/DEPLOY.md).


The repo deploys as one Vercel project with two [services](https://vercel.com/docs/services), set up in `vercel.json`:

| Service | Folder | Public path | What it is |
|---|---|---|---|
| `api` | `backend/` | `/api/*` | The FastAPI app (`app.main:app`), including `/api/docs` |
| `web` | `frontend/` | everything else | The static web app |

Both share one domain, so the browser calls `/api/...` on the same origin and the sign-in cookie just works. Neither service calls the other server-side, so there are no service bindings.

1. In Vercel, **Add New → Project** and import `sachinndhimann/10-sankalp`. Vercel reads the services from `vercel.json`.
2. Add a Postgres database: **Storage → Marketplace → Neon** (or any Postgres) and connect it to the project. It sets `DATABASE_URL` for you. Vercel's own disk is temporary, so without a database your data would vanish.
3. Under **Settings → Environment Variables** add `GOOGLE_CLIENT_ID` and `SECRET_KEY` (a long random string). `COOKIE_SECURE` turns on by itself on Vercel.
4. Deploy, then add your Vercel address (for example `https://10-sankalp.vercel.app`) to **Authorized JavaScript origins** on your Google OAuth client.

To run both services the way Vercel does: `npm i -g vercel`, then `vercel dev` in the repo root. Plain `uvicorn` (above) still serves everything from one process.

## Run with Docker

```bash
docker build -t ten-sankalps .
docker run -p 8000:8000 -v sankalp-data:/data \
  -e GOOGLE_CLIENT_ID=... -e SECRET_KEY=... ten-sankalps
```

Put it behind HTTPS (and set `COOKIE_SECURE=1`) for anything beyond your own machine.

## Tests

```bash
cd backend && pytest -q
```

They cover sign-in (Google token verification is stubbed), check-ins, notes, diary, expenses, the food plan, streaks, per-user isolation and backup round-trips. GitHub Actions runs them on every push.

## API

All endpoints except `/api/health` and `/api/auth/*` need a signed-in session.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/auth/config` | Public Google client ID, and whether dev login is on |
| POST | `/api/auth/google` | `{credential}` from Google → session cookie |
| POST | `/api/auth/dev` | `{email, name}` (only with `ALLOW_DEV_LOGIN=1`) |
| POST | `/api/auth/logout` | End the session |
| GET | `/api/me` | The signed-in user |
| GET | `/api/sankalps` | The ten sankalps (ids `s1`…`s10`) |
| GET | `/api/days?start=&end=` | Check-ins, notes, amounts and diary per day |
| PUT | `/api/days/{date}/sankalps/{id}` | Partial update: `{done?, note?, qty?, clear_qty?}` |
| GET/PUT | `/api/days/{date}/diary` | `{text}` |
| GET | `/api/expenses?month=YYYY-MM` | Items, total and per-category totals |
| POST | `/api/expenses` | `{date, amount, category, note, id?}` (a client id makes retries safe) |
| DELETE | `/api/expenses/{id}` | |
| GET/PUT | `/api/food/{YYYY-MM}` | Sankalp 5's monthly `{add, cut}` |
| GET | `/api/progress?end=&days=30` | Kept days, current and best streaks, % kept |
| GET | `/api/notes?sankalp=` | Everything logged, newest first |
| GET | `/api/backup` | All your data as JSON |
| POST | `/api/backup/restore` | Merge a backup into your account |

Added in 1.1 (all need sign-in; the MCP endpoint needs a bearer token):

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/voice/parse` | `{text, date, lang}` → a proposal (check-ins, expenses, diary, wisdom, food). Saves nothing. |
| POST | `/api/voice/commit` | Save a proposal as edited. Diary text and notes are appended, never overwritten. |
| GET | `/api/reflection?period=week\|month&end=&lang=` | AI (or basic) reflection, saved after the first call; `refresh=true` rewrites |
| GET | `/api/recap/{YYYY-MM}` | Food add/cut vs last month, travel and giving tallies, pages, spending |
| GET | `/api/year/{year}` | Totals, best streak, per-month counts for the share card |
| GET/POST/DELETE | `/api/wisdom`, `/api/wisdom/{id}` | Wisdom journal |
| GET | `/api/wisdom/daily` | The line of the day (yours when you have one, else a classic) |
| GET/POST | `/api/shield` | Weekly streak shield status / cover one missed day from the last 7 |
| GET/PUT | `/api/prefs` | Time zone, reminder, flower theme |
| GET/POST/DELETE | `/api/tokens` | Personal access tokens (browser session only; the token is shown once, only its hash is stored) |
| GET | `/api/status` | Yes/no view of what is configured (no secrets) |
| GET/POST/DELETE | `/api/push/config`, `/api/push/subscribe`, `/api/push/unsubscribe`, `/api/push/test` | Web Push devices |
| POST | `/api/cron/reminders` | The reminder job (bearer `CRON_SECRET`) |
| GET | `/.well-known/oauth-protected-resource`, `/.well-known/oauth-authorization-server` | OAuth discovery for MCP clients |
| POST | `/api/oauth/register`, GET/POST `/api/oauth/authorize`, POST `/api/oauth/token` | Dynamic registration, consent page, token exchange |
| GET/DELETE | `/api/oauth/grants` | Connected apps |
| GET | `/api/billing/status` | Plan, Pro or not, prices, today's AI allowance |
| POST | `/api/billing/checkout`, `/api/billing/verify`, `/api/billing/cancel` | Start a payment, confirm it by signature, stop renewing |
| POST | `/api/billing/webhook` | Razorpay events (HMAC-verified, each applied once) |
| GET | `/api/export.csv` | Everything as CSV (Pro) |
| POST | `/api/mcp` | MCP (JSON-RPC over HTTP), `Authorization: Bearer sk_sankalp_…` |

Dates are the user's local calendar dates (`YYYY-MM-DD`), as chosen by the browser.

## Bringing over data from the first version

The first version of this app kept data inside a Claude artifact. Its backup format is the same one this backend uses: in the old app open **Progress → Restore from backup → Copy backup**, then in this app open the same panel, paste it and press **Restore**.


## Free and Pro

Everything is free until Razorpay is configured (see [docs/DEPLOY.md](docs/DEPLOY.md)); then plans are enforced.

| | Free | Pro |
|---|---|---|
| Ten sankalps, flower, streaks, diary, expenses, notes, progress, English/Hindi | yes | yes |
| Wisdom journal, monthly recap, streak shield, JSON backup and restore | yes | yes |
| Voice log | a few AI readings a day (`FREE_AI_DAILY`), then simple rules | AI all day |
| Reflections | built-in summary | AI reflections |
| Year-in-review share card | no | yes |
| Push and email reminders (the in-app reminder stays free) | no | yes |
| CSV export | no | yes |
| Claude / MCP connector and tokens | no | yes |

Pro is sold as monthly or yearly subscriptions (Razorpay Subscriptions, UPI AutoPay or card) and a one-time lifetime unlock (Razorpay Orders). Access follows the period that was paid for: if a renewal fails or a subscription is cancelled, Pro simply ends when the paid period does. A refund of the lifetime payment removes it. Photos are not part of the app yet, so nothing is gated on them.

## Use it from Claude and other AI tools (MCP)

1. In the app open **More → AI tools**, create a token and copy it (it is shown once).
2. Add the server. For Claude Code:

   ```bash
   claude mcp add --transport http sankalp https://YOUR-APP/api/mcp \
     --header "Authorization: Bearer sk_sankalp_..."
   ```

   Any MCP client that supports remote HTTP servers with a custom `Authorization` header works the same way. For **Claude.ai**, add a custom connector with the address `https://YOUR-APP/api/mcp` and sign in when asked: the server speaks OAuth 2.1 (discovery, dynamic client registration, authorization code with PKCE, rotating refresh tokens), so no token is needed. Connected apps are listed, and can be disconnected, under More → AI tools.
3. Tools: `get_today`, `get_progress`, `get_summary`, `get_monthly_recap`, `log_checkin`, `add_expense`, `list_expenses`, `write_diary`, `add_wisdom`, `list_wisdom`.

A token can read and write all of your data. Delete it in the app to revoke it.

## Notes on the extras

- **Reminders** are real Web Push when `VAPID_*` and `CRON_SECRET` are set and a scheduler calls `/api/cron/reminders` (a GitHub Actions workflow is included): they arrive even when the app is closed, once per day, only if nothing is logged yet, within three hours after the chosen time in the person's own time zone. Without push set up they fall back to an in-app banner and browser notifications while the app is open. If email is configured it is the fallback when no push device works. See [docs/DEPLOY.md](docs/DEPLOY.md).
- **Voice** uses the browser's built-in speech recognition (Chrome, Edge and Safari support it; Firefox does not). Where it is missing, use your keyboard's microphone or paste from a dictation app.
- **Streak shield**: one per ISO week, covers one missed day in the last 7 days, and counts toward the overall streak (not the per-sankalp streaks).
- On Vercel the AI daily limit is counted per serverless instance, so treat it as a guard, not a quota.
