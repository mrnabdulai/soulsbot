# Soulsbot

An AI that fights Dark Souls III bosses on a real PS5. It reads the fight from the console's live memory, a language model picks the strategy, and a reflex loop dodges and attacks through a virtual controller.

**This is the `jev` branch: Jev, TypeSafe's decision model, picks the strategy. It has not been used in a real fight yet.** The wins below were played with GPT-6 Luna, on [`main`](../../tree/main).

The bot has beaten **Soul of Cinder**, the final boss, twice.

| | Win 1 | Win 2 (filmed) |
|---|---|---|
| Length | 214 s | 217 s |
| Flasks used | 2 | 5 |
| Lowest health | 609 of 1000 | 49 of 1000 |

It lost the first seven tries. Between tries, the log of each fight was used to fix what killed it. Both wins are in [`fights/`](fights/): every frame, with health, distance, his attack and the buttons pressed.

## How it works

```
PS5                                    Computer
┌──────────────────────┐    UDP    ┌───────────────────────────────────┐
│ agent.elf            │ ────────> │ reflexes, about 50 times a second │
│  reads game memory   │           │  which attack, how far in? roll,  │
│  holds a virtual pad │ <──────── │  hit, drink or walk               │
└──────────────────────┘  buttons  │              ^                    │
                                   │              │ plan               │
                                   │ model, about every 3 seconds      │
                                   │  aggressive, balanced or safe     │
                                   └───────────────────────────────────┘
```

- **Agent** (`agent/agent.c`): a small program on the console. It reads the game's memory and presses buttons.
- **Reflexes** (`bot.py`): knows when each attack can hurt, and plans rolls that are safe through a whole combo. This is plain code, because a model is far too slow for a dodge.
- **Strategy** (`Strategist` in `bot.py`): the model sees both health bars and the recent hits, and picks how greedy to be.
- **Learning** (`lessons.json`, `learn.py`): how long each move lasts, what usually follows and which hits the game files don't list.

How much the model adds over the reflexes alone (`--no-ai`) has not been measured.

## Branches

| Branch | Strategy model | State |
|---|---|---|
| `main` | GPT-6 Luna (OpenAI) | Both wins were played with this |
| [`jev`](../../tree/jev) | Jev (TypeSafe, through OpenRouter) | Written, but not yet used in a real fight |

Only the `Strategist` differs, so any model that can pick one of three options will fit.

## What you need

- A PS5 of your own that already runs homebrew, with an ELF loader on port 9021 and the kernel log on port 3232. Tested on firmware 14.42 only.
- Your own copy of Dark Souls III: `CUSA07439`, version 1.03. Other versions keep things at other addresses.
- Python 3.10 or newer. There is nothing to install.

**Offline single-player only.** Do not use this online.

The agent has no password: while it runs, anyone on your network can read the console's memory through port 9113. Use a network you trust.

## Setup

1. Build the agent with the [PS5 payload SDK](https://github.com/ps5-payload-dev/sdk) (a version that supports your firmware) and a checkout of [PS5_DevLoop](https://github.com/griches/PS5_DevLoop):

   ```bash
   PS5_PAYLOAD_SDK=/path/to/sdk DEVLOOP=/path/to/PS5_DevLoop agent/build.sh
   ```

2. Make `hits.json`, the attack timings, from your own copy of the game. Point this at a folder with its unpacked `chr/c####.anibnd.dcx` files:

   ```bash
   python3 tools/extract_hits.py /path/to/chr
   ```

   No game files or data extracted from them are in this repository.

3. Copy `.env.example` to `.env` and add your [OpenRouter](https://openrouter.ai) key.

## Use

```bash
export PS5_HOST=192.168.1.50     # your console
python3 bot.py check             # read-only: what can it see?
python3 bot.py fight             # waits, then takes over when you walk into the arena
python3 bot.py fight --no-ai     # reflexes only
```

Load your character, stand near the boss's fog door, start `fight`, walk in and put the controller down. When the fight ends, press the PS button to get your controller back. Estus must be the selected item.

## Another boss

The timings cover every enemy, but expect to lose a few tries. Each boss has moves that need their own answer; the tables at the top of `bot.py` (`RETREAT`, `ANSWERS`, `HUG`, `DELAYED`) hold the ones for Soul of Cinder (`c5280`). After a fight, keep `last-fight.csv` and feed your logs to `learn.py`.

## Tests

```bash
python3 bot.py sim               # simulated fights against an invented boss
python3 tests/test_live.py       # the live code against a fake console
python3 tests/test_phase.py      # his special moves (needs hits.json)
```

## License and thanks

GPL-3.0-or-later. The virtual controller comes from [PS5_DevLoop](https://github.com/griches/PS5_DevLoop) (GPL-3.0-or-later). Built with the [PS5 payload SDK](https://github.com/ps5-payload-dev/sdk).

Not affiliated with FromSoftware, Bandai Namco, Sony, OpenAI or TypeSafe.
