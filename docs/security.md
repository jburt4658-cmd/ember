# Keeping EMBER's keys safe

| Key | What it protects | If it leaked |
|---|---|---|
| `update.key` (secret `UPDATE_SIGNING_KEY`) | System updates and the Store catalog | Someone could push their own "update" to every console. **The most important one.** |
| `licence.key` (your PC only) | Backer licences, paid games | Free backer games for anyone. |
| `submission.key` (secret `SUBMISSION_KEY`) | Game uploads before they're published | Unpublished (paid) games could be read. |
| `motion-firmware.key` (secret `MOTION_FIRMWARE_KEY`) | Motion controller firmware updates (over Bluetooth) | Someone could put their own firmware on controllers near them. |

Keep an offline backup of all four (e.g. on a USB stick in a drawer). If
`update.key` is lost, consoles can never be updated again. If
`motion-firmware.key` is lost, controllers can only be updated from a PC by USB
(with firmware carrying a new key).

## One-time setup: protect the signing key

The release and Store workflows run in a GitHub **environment** called
`signing`. Set it up so only your main branch can use the key:

1. **Settings > Environments > signing** (it appears after the next release or
   Store publish; or click **New environment** and name it `signing`).
2. **Deployment branches and tags**: choose **Selected branches and tags** and
   add `claude/ember-os-initial` (the default branch).
3. **Environment secrets > Add secret**: `UPDATE_SIGNING_KEY`, the contents of
   `update.key`; and `MOTION_FIRMWARE_KEY`, the contents of `motion-firmware.key`
   (the "Publish motion controller firmware" workflow).
4. **Settings > Secrets and variables > Actions**: delete the repository-level
   `UPDATE_SIGNING_KEY` (the environment now holds it).
5. **Settings > Branches > Add branch ruleset** for `claude/ember-os-initial`:
   block force pushes and deletion; require a pull request for anyone but you.
   So nobody else can change the release workflow on that branch.

Optional: under the environment, **Required reviewers** = you. Then every
release and Store publish waits for your click: safest, but every Developer
Console publish needs approving too.

## Who gets access to what

- **You (and trusted team members)**: the GitHub repository and the Developer Console.
- **Outside developers**: the developer portal (their own accounts, no GitHub
  access) and devkits with Developer mode. Never repository write access or a
  GitHub token for this repository.
