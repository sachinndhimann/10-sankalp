# Deploying Ten Sankalps on Vercel

The repo deploys as two Vercel services (see `vercel.json`): `web` (the static app in `frontend/`) and `api` (FastAPI in `backend/`).
`/api/*` and `/.well-known/*` go to `api`, everything else to `web`.

Only you can do the steps marked **you**; the code side is done.

## 1. Database (Neon)

1. **You:** in Neon, reset the password of the role you pasted into chat earlier (that connection string has been seen in a chat). Copy the new pooled connection string.
2. **You:** in Vercel, Project → Settings → Environment Variables, add `DATABASE_URL` = that string, for Production and Preview.
3. Tables are created automatically the first time the API starts, and new tables are added on later deploys. Nothing to run by hand. (Optional check from your laptop: `cd backend && DATABASE_URL=... python -m scripts.init_db`.)

## 2. Sign-in (Google)

1. **You:** Google Cloud Console → APIs & Services → Credentials → Create OAuth client ID → *Web application*.
2. Add **Authorized JavaScript origins**: your production URL (for example `https://10-sankalp.vercel.app`) and, if you want sign-in on previews, each preview URL you use (Google does not allow wildcards).
3. Copy the client ID into Vercel as `GOOGLE_CLIENT_ID`.
4. `SECRET_KEY` = a long random string (`python -c "import secrets; print(secrets.token_urlsafe(48))"`). Without it the server refuses to sign anyone in.

## 3. Check it

Open `https://YOUR-APP/api/status`. Every line you set up should read `true`:

```json
{"database": true, "database_kind": "postgresql", "google_sign_in": true, "secret_key": true, "ai": false, "push": false, "cron_secret": false, "email_fallback": false, "oauth_for_mcp": true, "on_vercel": true}
```

If `database` is `false`, `DATABASE_URL` is missing or wrong. Redeploy after changing any variable.

## 4. Optional: AI

`ANTHROPIC_API_KEY` turns on the AI for voice parsing and reflections. Without it, simple rules are used.

## 5. Optional: real reminders (Web Push)

1. `cd backend && python -m scripts.gen_vapid` prints `VAPID_PRIVATE_KEY`. Set it on Vercel together with `VAPID_SUBJECT=mailto:you@yourdomain` (a real contact address).
2. Set `CRON_SECRET` on Vercel to a long random string.
3. Schedule the job. Vercel Hobby only allows daily crons, so the repo ships a GitHub Actions workflow (`.github/workflows/reminders.yml`) that runs every 10 minutes. In GitHub → Settings → Secrets and variables → Actions add `APP_URL` (your production URL) and `CRON_SECRET` (same value as on Vercel). On Vercel Pro you can use Vercel Cron instead (`GET /api/cron/reminders`, which sends `Authorization: Bearer $CRON_SECRET` by itself).
4. In the app: More → Reminder → turn on, allow notifications, press "Send a test reminder". On iPhone the app must be added to the Home Screen first.
5. Optional email fallback (used when a person has no working push device): create a [Resend](https://resend.com) account, verify a sending domain, set `RESEND_API_KEY` and `EMAIL_FROM` (for example `Ten Sankalps <hello@yourdomain>`).

## 6. Optional: connect Claude.ai

Nothing to configure. In Claude.ai: Settings → Connectors → Add custom connector → `https://YOUR-APP/api/mcp` → sign in with Google when asked and press Allow. Disconnect any time under More → AI tools → Connected apps.
If you use a custom domain behind a proxy, set `PUBLIC_URL` to the public address so the OAuth links are right.

## Environment variables at a glance

| Variable | Needed for | Required |
|---|---|---|
| `DATABASE_URL` | Real storage (otherwise data lives in `/tmp` and is lost) | yes |
| `GOOGLE_CLIENT_ID` | Sign-in | yes |
| `SECRET_KEY` | Session cookies and OAuth approvals | yes |
| `ANTHROPIC_API_KEY` | AI voice parsing and reflections | no |
| `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` | Web Push | for push |
| `CRON_SECRET` | Protects the reminder job (also a GitHub secret) | for push |
| `RESEND_API_KEY`, `EMAIL_FROM` | Email fallback | no |
| `PUBLIC_URL` | Only behind a custom proxy | no |
