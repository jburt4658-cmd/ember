# Backer units and paid games

Kickstarter backers get one paid game from the Store, free. Each backer console
is set up once at the factory; the backer then picks their game in the Store
(**FREE FOR BACKERS**). The choice is permanent.

## Setting up a backer console (factory)

You need: the console on the same network as your PC, Python 3 with
`pip install cryptography`, `tools/ember-factory.py`, and the licence key
`licence.key` (keep it private, with a backup, like `update.key`).

1. On the console: **Settings > Developer mode**, turn it on. Note the address and PIN.
2. On your PC:

   ```
   python ember-factory.py 192.168.1.50 123456 --key licence.key
   ```

3. Turn Developer mode off.

The tool installs a signed backer licence on the console and adds the console
to `store/devices.json` (directly on GitHub if the `gh` tool is installed and
logged in; otherwise in a local `devices.json` to commit). The Store
republishes automatically when that file changes; until then the console can
claim its game but not download it yet. Every console set up is also recorded
in `provisioned.csv`.

Install EMBER on the console **before** setting it up. A console that is
reinstalled from USB with a full wipe gets a new identity and needs setting up
again (a settings or factory reset keeps it).

## Paid games

Add `"price": "4.99"` to a game's `manifest.json`. When the Store is published,
paid packages are encrypted; only consoles in `store/devices.json` that own the
game (a backer's chosen game) can unlock them. Buying games isn't available
yet: other consoles see the price and "Coming soon".

Protection is deliberately light: it stops the packages being downloaded and
played from the web or copied to another console, but someone with full
control of a console's hardware could get round it, as on any console.
