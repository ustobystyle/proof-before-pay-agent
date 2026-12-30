# Proof Before Pay

**A personal agent that only clears a bill for what actually arrived.**

The shop billed me $200 for 10 ugly sweaters. Eight have a delivery slip. My agent clears $160, holds $40, and asks for the two missing slips. When the slips land in GitHub, the last two sweaters appear on the line and the amount rises to $200.

- Live agent on its Sprite: https://proof-before-pay-casml.sprites.app
- Chasing issue it opened itself: https://github.com/ustobystyle/proof-before-pay-agent/issues/1

Built for [Fly.io Hack-mas 2026](https://fly.io/hackmas/).

## What it does

1. **Wakes** when the page is opened, and reads `inbox/` in this repository through the GitHub Sprites connector.
2. **Decides** with fixed rules. A piece is cleared only if it was ordered, the price matches, and it has its own delivery slip.
3. **Acts.** With `CHASE_ISSUES=1`, it keeps one GitHub issue open while slips are missing and closes it when they arrive.
4. **Remembers** every slip it has read, by Git hash, and every change in the amount. Then it sleeps.

Try to trick it on the page: send the same bill twice (+$0), or bill for fruitcakes nobody ordered ($60 blocked).

## Why it needs a Sprite

| Sprite feature | How the agent uses it |
|---|---|
| Connector | Every GitHub call goes through the gateway. There is no token in the code, the environment or the disk. |
| Persistent disk | `data/memory.json` keeps the history and the slips already read, so a wake only fetches new files. |
| Sleep and wake on request | Nothing polls. Opening the page wakes the agent. |

## What is real

- The shop, bills and slips are made-up examples.
- GitHub reads and issues are live. If the connector fails, the page says so and shows the last good check.
- No language model is involved in any amount. The rules are in [`engine.py`](engine.py), in whole cents.
- It never moves money.

## Safety choices

- The repository is fixed when the service starts. No visitor input reaches a GitHub path.
- Visitors can only read. The "trick it" buttons run the rules on a copy in memory.

## Run it

Python 3 standard library only.

```bash
python3 -m unittest discover -s tests
python3 app.py    # http://localhost:8080, using the example files
```

On a Sprite, from a clone at `/home/sprite/app`:

```bash
fly sprites services register -s proof-before-pay http --port 8080 --cwd /home/sprite/app \
  --env GITHUB_REPO=ustobystyle/proof-before-pay-agent --env CHASE_ISSUES=1 -- python3 app.py
```

After changing `inbox/`, run `python3 scripts/record.py` to refresh the recorded copy.

Fonts: Bowlby One and Karla, under the SIL Open Font License (`docs/fonts/`).
