# Working notes for this fork

This is `rathjo14/strikers`, a personal fork of `new-coke/strikers`, the native PC port of Super
Mario Strikers. The owner plays on Windows, is not a programmer, and wants plain-language updates.
All work is on the branch `claude/goalie-types`. Never push to `new-coke/strikers`.

## What the fork adds (all under `smstrikers-port/`)

- **Goalie types** — `include/port/goalie_types.h`, `src/platform/goalie_types.cpp`. Six types
  (standard, wall, acrobat, sweeper, ironclad, launcher), each a row of multipliers over what the
  disc's `goalie.ini` loaded, applied in `CreateGoalie` (`src/Game/CharacterTemplate.cpp`). Whether a
  shot goes in is decided by the shooter in `cFielder::CalcRegularShot` (`src/Game/AI/Fielder.cpp`),
  so one hook there scales that chance by the defending goalie's type.
- **Goalie picker** — `src/Game/FE/feCaptainComponent.cpp`. On the captain screen, X on the
  sidekick step cycles the side's type; a label cloned from the sidekick name (`PortFEClone`) shows
  it one line below. Clones are freed in `~ChooseCaptainsSceneV2`.
- **Character roles** — `include/port/character_roles.h`, `src/platform/character_roles.cpp`.
  Per-character multipliers and rating offsets, applied in `CreateCharacter`. Sidekicks copy their
  captain's aggression, deking, passing, shot and pass speeds at every kick-off (`cTeam` reset in
  `src/Game/Team.cpp`), so a sidekick's role only uses movement, shooting rating, body and items.
- Settings in `strikers.ini`: `goalie_home`, `goalie_away`, `character_roles = 0` to turn roles off.
- **Online:** all of the above is off whenever `PortOnlineActive()` is true, because the match
  description the two machines agree on (`src/platform/online/desc.cpp`) has no fields for it.

## What has and has not been checked

- The Windows build passes on GitHub Actions (workflow `release`, input `platform=windows-x86_64`,
  `dry_run=true`, run from this branch). The owner has played one match with it.
- Nobody has yet confirmed where the goalie label lands on screen, or tuned any of the numbers.
  Every multiplier is a first guess.

## Driving the game from a script

The port can be driven without a person, which is how to test menu and balance changes:

- `STRIKERS_CONTROL=<file>`: the game reads lines appended to that file. Verbs: `press`, `stick`,
  `cmd`, `shot` (save a screenshot), `dump`, `echo`, `prompts`, `quit`. Each line is acknowledged on
  stderr with its frame. See `include/port/control.h` and `src/platform/control.cpp`.
- `[debug]` keys in `strikers.ini.example`: `team1`, `team2`, `sidekick1`, `sidekick2`,
  `force_stadium`, `overlay`.
- `STRIKERS_BENCHMARK` runs the AI-vs-AI demo match (`include/port/benchmark.h`).

Read those files before relying on any of this; it has been read here, not yet used.

## Running and building on the owner's PC

- The owner's own disc image and a downloaded build are in `Desktop\Mario Soccer`. The game needs
  that disc image; never download game data from anywhere.
- Building locally: see the Development page of the upstream wiki
  (`https://github.com/new-coke/strikers/wiki/Development#windows`). Until a local build works, a
  change is tested by pushing and running the `release` workflow, about ten minutes.

## What the owner asked for next, in the order agreed

1. Stat bars for each captain and sidekick on the captain screen.
2. A proper goalie step after the sidekick step (captain, sidekick, goalie, ready), replacing the X
   button. This should also cover the Super Team, which skips the sidekick step.
3. Goalies that look different by type. Characters have no colour tint; they have a texture swap
   (`gl_ModifyAddMapping` in `src/Game/Drawable/DrawableCharacter.cpp`), so types need their own
   textures, which could be generated from textures exported from the owner's disc.

Longer term: online play with friends using this build, which means carrying the goalie types and
the roles setting in the online match description and refusing to connect to builds without them.
