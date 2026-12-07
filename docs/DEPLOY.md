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

## 7. Optional: paid plans (Razorpay)

Until this is done, the app is fully free and nothing is gated.

1. **You:** create a Razorpay account and finish KYC. Work in **Test mode** first.
2. **You:** Razorpay Dashboard → Account & Settings → API keys → generate keys. Set `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` on Vercel.
3. Create the subscription plans (once per mode): `cd backend && RAZORPAY_KEY_ID=... RAZORPAY_KEY_SECRET=... python -m scripts.razorpay_setup`. It prints `RAZORPAY_PLAN_MONTHLY` and `RAZORPAY_PLAN_YEARLY`; set them on Vercel. (Or create the two plans by hand in the dashboard under Subscriptions → Plans, with the same prices as `PRICE_MONTHLY` and `PRICE_YEARLY`.) **You** must also have Subscriptions enabled on your account; if the script says it is not enabled, ask Razorpay support to activate it.
4. **You:** Dashboard → Account & Settings → Webhooks → Add: URL `https://YOUR-APP/api/billing/webhook`, set a secret (any long random string, copy it into Vercel as `RAZORPAY_WEBHOOK_SECRET`), and tick: `subscription.activated`, `subscription.charged`, `subscription.halted`, `subscription.cancelled`, `subscription.completed`, `subscription.pending`, `subscription.paused`, `subscription.resumed`, `subscription.updated`, `order.paid`, `refund.processed`.
5. Optionally set `PRICE_LIFETIME` (default ₹2,999) and `FREE_AI_DAILY` (default 3). Put your own email in `PRO_EMAILS` so you always have Pro.
6. Redeploy. `/api/status` should now show `"billing": true` and `"razorpay_plans": true`.
7. Test with Razorpay's test cards/UPI (`success@razorpay` for UPI) on the Pro screen: pick a plan, pay, and the app should show Pro straight away; the webhook then keeps it in step. Check Dashboard → Webhooks → recent deliveries show 200.
8. Switch to **Live mode**: generate live keys, run the plan script again with live keys, create the webhook again in live mode, and replace all the Razorpay env vars on Vercel.

Things to know: UPI AutoPay mandates have per-charge limits (₹15,000 without extra authentication), which these prices are far below. Razorpay charges its own fees on each payment. You are responsible for GST, invoicing and a refund policy; the app does not issue invoices.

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
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | Paid plans (all three together) | for payments |
| `RAZORPAY_PLAN_MONTHLY`, `RAZORPAY_PLAN_YEARLY` | Subscription plan ids | for subscriptions |
| `PRICE_MONTHLY`, `PRICE_YEARLY`, `PRICE_LIFETIME` | Prices shown (rupees) | no (149, 999, 2999) |
| `FREE_AI_DAILY` | Free AI readings per day | no (3) |
| `PRO_EMAILS` | Emails that always have Pro | no |
