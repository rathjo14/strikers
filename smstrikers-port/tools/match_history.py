"""Build a private Match Lab for Grudge Matches and linked online games, separate from published lab runs."""
import argparse
import os
from pathlib import Path
import re
import sys

import match_stats as lab


def history_folder():
    if os.environ.get("STRIKERS_USER_DIR"):
        user = Path(os.environ["STRIKERS_USER_DIR"])
    elif sys.platform == "win32":
        user = Path(os.environ["APPDATA"]) / "Super Mario Strikers"
    elif sys.platform == "darwin":
        user = Path.home() / "Library/Application Support/Super Mario Strikers"
    else:
        user = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "Super Mario Strikers"
    return user / "match-history"


def read_game(path):
    """Only the game can finalize a recording. Never infer a result from the last play."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or not lines[0].startswith(("[history] mode=grudge ", "[history] mode=online ")):
        raise ValueError("missing match header")
    info = lab.fields_of(lines[0])
    if not re.fullmatch(r"\d+-\d+", str(info["id"])) or not isinstance(info["started"], int):
        raise ValueError("invalid match ID or time")
    if not lines[-1].startswith("[report] end ") or sum(l.startswith("[report] match ") for l in lines) != 1:
        raise ValueError("unfinished or combined report")
    if info["mode"] == "online":
        confirmed = [line for line in lines if line.startswith("[confirmed] ")]
        if len(confirmed) != 1 or not re.fullmatch(r"\[confirmed\] tick=\d+ hash=h[0-9a-f]{16}", confirmed[0]):
            raise ValueError("missing confirmed online result")
    m = lab.parse_report(lines)
    if not m or m["format"] not in lab.FORMATS or m["capped"] or m["n"] != lab.fields_of(lines[-1])["n"]:
        raise ValueError("incomplete report")
    players = m["players"]
    if [(p["side"], p["slot"]) for p in players] != [(i // 5, i % 5) for i in range(10)]:
        raise ValueError("missing or repeated player")
    teams = []
    for offset in (0, 5):
        team = (players[offset]["class"], players[offset + 1]["class"])
        teams.append(len(lab.COMBOS) if team[0] == "superteam" else lab.COMBOS.index(team))
    plays = lab.pack(lab.derive(m, lab.parse_plays(lines)))
    track = lab.pack_track(lines)
    meta = {"id": info["id"], "started": info["started"], "build": str(info["build"]), "mode": info["mode"],
            "pads": [info["pad%d" % i] for i in range(4)], "stadium": info["stadium"],
            "rules": lab.rules_of([m]), "roles": m["roles"], "goalies": [m["goalie0"], m["goalie1"]],
            "tracked": bool(track)}
    row = lab.board_row(m, info["id"], None, None, *teams)
    return row + [meta], plays, track


def build(folder, target, open_after=False):
    # Load only the list on opening. The selected replay loads from its own script,
    # keeping the cost of viewing one match independent of how many seasons we keep.
    games = {}
    skipped = 0
    for path in sorted(folder.glob("*.txt")):
        try:
            row, plays, track = read_game(path)
        except (ValueError, KeyError, IndexError, TypeError, OSError, OverflowError) as error:
            print("Skipped %s (%s)" % (path.name, error), file=sys.stderr)
            skipped += 1
            continue
        key = row[0]
        if key in games:
            continue
        games[key] = row
        lab.script(target / "data" / (key + ".js"), "BOARD.localGame", key, plays, track)

    rows = sorted(games.values(), key=lambda r: (r[-1]["started"], r[0]), reverse=True)
    data = {"history": rows, "skipped": skipped, "captains": lab.CAPTAINS, "sidekicks": lab.SIDEKICKS,
            "names": dict(lab.NAMES, superteam="Super Team"), "fields": lab.COUNTED, "kinds": lab.KINDS,
            "versions": []}
    lab.script(target / "data" / "index.js", "BOARD.index", data)
    page = target / "index.html"
    page.write_bytes((Path(__file__).parent / "match_board" / "index.html").read_bytes())
    if open_after:
        from match_profiles import open_viewer
        folder.mkdir(parents=True, exist_ok=True)
        open_viewer(target, folder / "profiles.sqlite3", rows)
    return page, len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="folder", type=Path, default=history_folder(), help="game's match-history folder")
    parser.add_argument("--to", type=Path, help="private viewer folder, defaults to board under the recordings")
    parser.add_argument("--open", action="store_true", help="open My Matches after refreshing it")
    args = parser.parse_args()
    page, count = build(args.folder, args.to or args.folder / "board", args.open)
    print("%d completed matches. Open %s" % (count, page))


if __name__ == "__main__":
    main()
