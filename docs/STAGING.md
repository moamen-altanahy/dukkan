# Staging: a second deployment with its own data

A preview deployment on the free plan answers 302 to Vercel Authentication, so a stranger cannot open
it. That is not staging. Staging here is a **second Vercel project** built from the `staging` branch,
public by nature, with **its own database** and a `DATABASE_URL` that exists only in that project.

## Steps (once the deployment quota resets)

1. Create the branch locally and push it once:
   ```bash
   git checkout -b staging && git push -u origin staging && git checkout main
   ```
2. In Vercel, add a new project from the same repository, with **Production branch = `staging`**.
   Name it `<project>-staging`. Do not reuse the production project.
3. Create a separate database for it (a new Neon database, or a new database on the same server) and set
   `DATABASE_URL` in the staging project only. Never copy the production connection string into it.
4. Set `APP_VERSION=staging` and, where the project seeds on boot, `SEED_ON_BOOT=true`.
5. Deploy. The branch now builds on every push to `staging` and never touches production data.

## What proves it is real staging

```bash
curl -s https://<project>-staging.vercel.app/health        # 200, no login
curl -s https://<project>-staging.vercel.app/status.json   # the numbers of the staging build
```

- `/health` answers 200 without a cookie.
- `/status` is reachable from a browser that is not signed in to Vercel.
- The row counts in the staging database differ from production after a seed: it is a different database,
  not a copy.

## What staging must not be

- Not a preview URL: those are protected and expire.
- Not the production project with a different alias.
- Not a copy of the production database with real data in it.

## Status page

Section 4 of `/status` reads `status-sections.json` → `staging.url`. Fill it with the staging URL once the
project exists; until then it shows Pending with this reason.
