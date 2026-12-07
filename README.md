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
| `FRONTEND_DIR` | `../frontend` | Where the static frontend lives. |

Tables are created on startup. There are no migrations yet; add Alembic before changing the schema on a database with real data.

## Deploy to Vercel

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

Dates are the user's local calendar dates (`YYYY-MM-DD`), as chosen by the browser.

## Bringing over data from the first version

The first version of this app kept data inside a Claude artifact. Its backup format is the same one this backend uses: in the old app open **Progress → Restore from backup → Copy backup**, then in this app open the same panel, paste it and press **Restore**.
