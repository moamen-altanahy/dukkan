# Staging: a second Vercel project, not a preview

A preview deployment on the free plan answers 302 to Vercel Authentication, so a stranger cannot open
it. That is not staging. Staging is a **second Vercel project on the `staging` branch**, which deploys
as a *Production* deployment and is therefore public, with **its own database**.

## The recipe (same for every project in the set)

1. `vercel.com/new`, paste the repository URL, Import.
2. The form detects multiple applications: choose **Import single project**, then clear the Root
   Directory so it stays at the repository root. Set the project name to `<app>-staging`. Add
   `DATABASE_URL` with this app's own staging database connection string. Create Project.
3. Settings → Build and Deployment: confirm Root Directory is empty, Save.
4. Settings → Environments: open the **Production** row and set its branch pattern to the `staging`
   branch. Vercel then says every commit to that branch creates a Production Deployment.
5. Push a commit to the `staging` branch:
   ```bash
   git checkout -b staging && git push -u origin staging && git checkout main
   ```
6. Verify from a shell, not the browser:
   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' https://<app>-staging.vercel.app/health   # 200, no login
   curl -s https://<app>-staging.vercel.app/status.json                              # the staging build's numbers
   ```
   and a row count that differs from production: it is a different database, not a copy.

## Rules

- Never point the staging project at the production database, and never copy the production
  connection string into it.
- Never reuse the production project with a second alias.
- The staging database gets its own seed, so its row counts and its data are its own.

## Status page

Section 4 of `/status` reads `status-sections.json` → `staging.url`. Put the staging URL there once the
project exists; until then it shows Pending with the reason.

## Where this stands

Prepared, not built: the deploy quota is exhausted today. This file is the single push to make once it
resets, together with the nine-section status page already committed.
