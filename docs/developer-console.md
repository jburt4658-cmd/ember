# EMBER Developer Console

A web page for your team to publish games to the Store:
**https://jburt4658-cmd.github.io/ember/**

1. **Sign in** with a GitHub fine-grained token (the page shows how to make one:
   this repository only, Contents and Actions read/write). It's kept in your
   browser only.
2. **Submit a game**: drop a zip of the game folder. Set a price, or leave it
   empty for a free game. The zip is encrypted in your browser before it's
   uploaded, so paid games are never public.
3. **Checks** run automatically on GitHub (a few minutes):
   - ClamAV antivirus, with up-to-date signatures
   - the package: valid zip, no links or unsafe paths, no setuid files, size limits
   - the manifest and start file
   - programs: Linux x86-64 only
   - known malware patterns: crypto miners, reverse shells, attempts to use
     EMBER's system tools, keys or private state
   - things to double-check (warnings): sudo, download-and-run scripts, and
     what Python code can do (network, running commands, eval)
4. **Publish**: a submission that passed (or passed with warnings you've
   looked at) can be published to the Store. Failed ones can't.

Under the hood: submissions are `submission/...` branches (the
**Check submitted game** workflow), published games are stored encrypted in the
`store-sources` release and listed in `store/sources/` (the
**Publish submitted game** workflow), and the Store is rebuilt from them.

## One-time setup

- **Settings > Secrets and variables > Actions > New repository secret**:
  name `SUBMISSION_KEY`, value: the contents of `submission.key`. Keep a
  private backup of that file: without it, published console games can't be
  rebuilt.
- **Settings > Pages > Source: GitHub Actions**, then run the
  **Deploy Developer Console** workflow once (Actions tab).

The checks catch known malware and common tricks; they can't prove a game is
safe. Only give console access to people you trust.
