# EMBER developer portal

A website where outside developers sign up, submit games and see the checks;
you approve developers and games; approved games go into the Store.

**https://jburt4658-cmd.github.io/ember/dev/**

Developers never get access to the GitHub repository. The pieces:

- **Supabase** (free tier is fine to start): developer accounts, a database of
  developers, games and submissions, and private storage for uploads.
- **The portal page** (`docs/devportal/`): runs in the browser. Games are
  encrypted in the browser before upload (with `store/submission.pub`).
- **The `Developer portal sync` workflow** (`.github/workflows/devportal.yml`):
  every 10 minutes it scans new uploads (ClamAV and EMBER's checks), writes the
  report back for the developer, and publishes games you approved to the Store.

## One-time setup

1. **Create a Supabase project** at supabase.com (any region near you).
2. **Database**: SQL Editor > New query > paste all of `devportal/schema.sql` > Run.
3. **Sign-up emails**: Authentication > URL Configuration > Site URL =
   `https://jburt4658-cmd.github.io/ember/dev/`.
4. **Tell me the project's URL and anon key** (Project Settings > API), or put
   them in `docs/devportal/config.js` yourself. Both are safe to be public.
5. **GitHub > Settings > Secrets and variables > Actions**:
   - Variables tab: `SUPABASE_URL` = the project URL.
   - Secrets tab: `SUPABASE_SERVICE_KEY` = the **service_role** key (secret!
     never put it in the page or share it).
   - `SUBMISSION_KEY` should already be there (from the Developer Console).
6. **Make yourself admin**: sign up on the portal, then in the SQL Editor run
   ```sql
   update public.profiles set is_admin = true, approved = true
   where id = (select id from auth.users where email = 'you@example.com');
   ```

## Using it

- New developers sign up and wait for approval: approve them under **Developers**.
- Each game id belongs to the first developer who submits it, so nobody can
  overwrite someone else's game. The built-in games' ids are reserved.
- Submissions are checked within about 10 minutes. Under **Review** you see
  each report: **Approve and publish** (only if it passed, or passed with
  warnings) or **Don't approve** with a note the developer sees.
- Approved games are in the Store within about 10 minutes.
- Limits: 20 submissions per developer per day; uploads up to 4 GB.

Supabase's free plan has 1 GB of storage: uploads are deleted once published,
so that's plenty unless many big games wait for review at once.
