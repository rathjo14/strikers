#!/usr/bin/env python3
"""Play many computer-against-computer matches and add up what happened in them.

    match_stats.py run LABEL [--games N | --per-pair N] [--jobs N] [--set NAME=VALUE ...] [--title TEXT] [--note TEXT]
    match_stats.py run LABEL --pair luigi:koopa peach:toad --per-pair 100
    match_stats.py show LABEL
    match_stats.py compare LABEL_A LABEL_B
    match_stats.py verify LABEL REFERENCE_FOLDER
    match_stats.py board [LABEL ...]

A batch is one version of the game, played through a fixed list of matches. There are 32 teams, every
captain with every sidekick, and the list is made of weeks: in a week every team plays once, 16
matches. Over 62 weeks every team meets every other team at home and away, so --games 62 (the
default) is the whole of it, 992 matches, and a smaller --games is the first so many weeks: a fair
sample that is quicker to play. More than 62 starts round again with new seeds. Equivalently,
--per-pair 10 plays every pairing five times each way. Raise the count on the same label and
build to play just the additional seeds. Use --set STRIKERS_MATCH_TRACK=0 for stats without
position recordings (keep this setting the same when extending a batch).

--pair restricts a new batch to one matchup. It keeps the seeds and indices that those teams
would have in the full schedule, so the two schedules agree on their shared matches. Use show
or compare for these tests. They are excluded from the league board.

Each match is one run of the game with STRIKERS_MATCH_REPORT=1 (see include/port/match_report.h),
unpaced and on a fixed time step, so it takes seconds and the same seed plays the same match. The
list and its seeds never change, so two batches differ by the game they were played on and nothing
else.

The test rules, given to every match unless --set says otherwise: the hardest computer players
(STRIKERS_DEMO_SKILL=4), no items, no Super Strikes, no Bowser. --set passes any other variable to
every match, e.g. --set STRIKERS_CHARACTER_ROLES=0 for the disc's own characters.

The lab uses the null backend and skips submitting the match's views. It still runs every
gameplay frame. --set STRIKERS_MATCH_FAST=0 keeps the original null-backend path for timing
checks. --draw draws the matches. The normal lab opens a small window per process. --headless
uses SDL's dummy driver and the null backend for workers without a desktop.

A batch remembers the game it was played on (the built file's fingerprint, and the commit it was
built from) and will not be added to once the game has been rebuilt: a batch is one version.

Where things are, from the options or these variables:
    --exe   STRIKERS_STATS_EXE   the built game
    --data  STRIKERS_DATA        the disc image
    --out   STRIKERS_STATS_DIR   where batches are kept, one folder a label

A batch folder holds matches.json (everything counted), raw/ (each match's own report and
play-by-play, as the game wrote them), matches.csv and players.csv (for a spreadsheet) and
summary.txt (the tables `show` prints).

`board` writes the analytics board, a web page, into the folder `board` beside the batches (or
--to): every batch on this list of matches, or the ones named. Open its index.html.
"""

import argparse
import base64
import concurrent.futures
import csv
import gzip
import hashlib
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import time

CAPTAINS = ["mario", "luigi", "peach", "daisy", "wario", "waluigi", "yoshi", "donkeykong"]
SIDEKICKS = ["toad", "koopa", "hammerbro", "birdo"]
STATS = ["speed", "shooting", "passing", "skill", "strength"]
COMBOS = [(c, s) for c in CAPTAINS for s in SIDEKICKS]
NAMES = {"mario": "Mario", "luigi": "Luigi", "peach": "Peach", "daisy": "Daisy", "wario": "Wario", "waluigi": "Waluigi",
         "yoshi": "Yoshi", "donkeykong": "Donkey Kong", "toad": "Toad", "koopa": "Koopa", "hammerbro": "Hammer Bro",
         "birdo": "Birdo"}

# What every test match is played under, unless --set overrides it.
RULES = {"STRIKERS_DEMO_SKILL": "4", "STRIKERS_DEMO_ITEMS": "0", "STRIKERS_DEMO_SUPER_STRIKES": "0", "STRIKERS_DEMO_BOWSER": "0"}

# What the game's player line counts.
REPORTED = ["goals", "goals_first_time", "goals_super", "super_attempts", "shots", "shots_first_time", "shots_on_goal",
            "chance_before", "chance", "assists", "passes", "passes_all", "lobs", "passes_received", "passes_intercepted",
            "perfect_passes", "possession", "steals", "hits", "dekes", "deke_boosts", "tries_hit", "tries_slide", "landed_hit",
            "landed_slide", "landed_on_ball", "tackles_landed", "tackles_shrugged", "knocked_down", "shrugs", "tackles_dodged",
            "dodges", "fouls",
            "items_used", "items_hit", "saves", "catches", "distance", "t_def", "t_mid", "t_att", "ball_def", "ball_mid",
            "ball_att", "avg_forward", "avg_across", "t_down"]

# What this script works out from a match's play-by-play (see derive()).
DERIVED = ["sh_goal", "sh_saved", "sh_post", "sh_blocked", "sh_off", "sh_dist", "sh_power",
           "pa_done", "pa_lost", "pa_len", "pa_fwd", "pa_key", "pa_lob", "pa_lob_done",
           "touches", "lost_tackle", "lost_other", "won", "intercepts",
           "tk_tries", "tk_landed", "tk_ridden", "tk_missed", "tk_ball", "tk_won", "tk_late",
           "fouled", "faced", "conceded", "wu", "wu_shot", "wu_broken"]

COUNTED = REPORTED + DERIVED

WALL_LIMIT = 200          # seconds the game gives itself before it quits without a report
KILL_AFTER = 260          # seconds before this script stops a game that has not quit

SCHEDULE = 3              # changes whenever schedule() would deal different matches, so batches are never mixed
FORMATS = (2, 3, 4, 5)    # 3 added [track] lines, 4 e=, 5 the stadium net dimensions
DERIVE = 3                # changes whenever derive() counts differently; older batches are counted again from raw/
CYCLE = 2 * (len(COMBOS) - 1)   # 62 weeks: every team against every other, home and away


def default_jobs():
    # Ten matched twelve for throughput on the lab's 16-thread PC. Leave smaller
    # machines at the existing half-thread default. --jobs always takes precedence.
    threads = os.cpu_count() or 2
    return 10 if threads >= 16 else max(1, threads // 2)


def games_per_team(games=None, per_pair=None):
    if per_pair is not None:
        if games is not None or type(per_pair) is not int or per_pair < 2 or per_pair % 2:
            sys.exit("Use a positive even --per-pair count without --games, for equal home and away games.")
        return (per_pair // 2) * CYCLE
    if games is None:
        return CYCLE
    if type(games) is not int or games < 1:
        sys.exit("--games must be a positive whole number.")
    return games


def matchup(pair, per_pair):
    if pair is None:
        return None
    if per_pair is None or not isinstance(pair, (tuple, list)) or len(pair) != 2:
        sys.exit("--pair needs two teams and an explicit --per-pair count.")
    valid = {c + ":" + s for c, s in COMBOS}
    if pair[0] == pair[1] or any(not isinstance(team, str) or team not in valid for team in pair):
        sys.exit("Choose two different captain:sidekick teams, for example luigi:koopa peach:toad.")
    return sorted(pair)


def schedule(games, pair=None):
    """The matches of a batch: the same list every time. `games` is how many each team plays.

    The weeks are a round robin made the usual way (one team stays put, the rest go round a ring),
    then the same weeks again with home and away swapped.
    """
    n = len(COMBOS)
    selected = {COMBOS.index(tuple(team.split(":"))) for team in pair} if pair else None
    ring = list(range(n))
    random.Random(7919).shuffle(ring)
    half = []
    for _ in range(n - 1):
        half.append([(ring[i], ring[n - 1 - i]) for i in range(n // 2)])
        ring = [ring[0], ring[-1]] + ring[1:-1]

    matches = []
    for week in range(games):
        w = week % CYCLE
        mirrored = w >= n - 1
        w %= n - 1
        for k, (a, b) in enumerate(half[w]):
            if selected and (a not in selected or b not in selected):
                continue
            # Who is at home. A team moves one place round the ring each week, so going by the place
            # alone has it home and away in turn; the team that stays put goes by the week.
            swap = (w % 2 == 1) if k == 0 else (k % 2 == 1)
            if swap != mirrored:
                a, b = b, a
            index = week * (n // 2) + k
            matches.append({"index": index, "week": week, "seed": 1 + index,
                            "team1": COMBOS[a][0], "sidekick1": COMBOS[a][1],
                            "team2": COMBOS[b][0], "sidekick2": COMBOS[b][1]})
    return matches


def number(text):
    try:
        return int(text)
    except ValueError:
        try:
            return float(text)
        except ValueError:
            return text


def fields_of(line):
    return {k: number(v) for k, v in (w.split("=", 1) for w in line.split() if "=" in w)}


def read_lines(path):
    """The [report], [play] and [track] lines of a log or a raw file."""
    try:
        with open(path, "r", errors="replace") as f:
            return [line.rstrip("\n") for line in f if line.startswith(("[report] ", "[play] ", "[track] "))]
    except OSError:
        return []


def parse_report(lines):
    """A match with its players from its lines, or None if the match never ended."""
    match, players, ended = None, [], False
    for line in lines:
        if not line.startswith("[report] "):
            continue
        kind = line.split(None, 2)[1]
        if kind == "match":
            match = fields_of(line)
        elif kind == "player":
            players.append(fields_of(line))
        elif kind == "end":
            ended = True
    if match is None or not ended or len(players) != 10:
        return None
    match["players"] = players
    return match


def parse_plays(lines):
    """The plays, each at its moment in the play itself.

    The match clock (t=) stops for the slow motion of a perfect pass while the play goes on; from
    format 4 a line says how much play the clock has not counted so far (e=), and a play's moment
    here is the two together. By the end of a match that is about a second more than the clock.
    """
    plays = [fields_of(line) for line in lines if line.startswith("[play] ")]
    for e in plays:
        extra = e.pop("e", 0)
        if extra:
            e["t"] = round(e["t"] + extra, 2)
    return plays


# ---- what happened, worked out from the play-by-play ---------------------------------------------

TOUCH = ("has", "pass", "shot", "save", "catch")


def derive(match, plays):
    """Adds the DERIVED numbers to the match's players, and returns the plays with their outcomes.

    The game logs what a player does (a pass, a shot, a tackle begun). What came of it is read off
    what happens next:
      a pass is "done" when the next player to touch the ball is a team-mate, "lost" otherwise, and
        a "key" pass when that team-mate's next touch is a shot;
      a shot is a goal, saved, off the post, blocked (an opposing outfield player had it within a
        second) or off target (none of those);
      a tackle "landed" when it floored someone, was "ridden" when a stronger carrier shrugged it
        off or a more skilful one's deke beat it, and "missed" otherwise; one that landed on the player with the ball "won" it when the
        tackler's team touched the ball next;
      the ball is "lost" by whoever had it at their feet when the other team touched it next: to a
        tackle when they were floored or robbed by a slide, otherwise some other way.
    """
    players = {(p["side"], p["slot"]): p for p in match["players"]}
    for p in players.values():
        for k in DERIVED:
            p[k] = 0
    attack0 = match.get("attack0", 1) or 1
    goal_x = match.get("goal_x", 20.6)

    def player(s, p):
        return players.get((s, p))

    # Fold "got" (how the ball arrived) into the "has" beside it, and "perfect" into its pass.
    out = []
    for i, e in enumerate(plays):
        kind = e.get("k")
        if kind == "got":
            for f in plays[i + 1:i + 8]:
                if f.get("k") == "has" and (f["s"], f["p"]) == (e["s"], e["p"]) and f["t"] - e["t"] < 0.15:
                    f["how"] = e.get("how", "")
                    break
            else:
                # Taken and let go inside one frame: nobody "had" it, but it is still a touch.
                out.append(dict(e, k="has", from_s=-1, from_p=-1, free=0.0))
            continue
        if kind == "perfect":
            for f in reversed(out[-8:]):
                if f["k"] == "pass" and f["s"] == e["s"] and f.get("to_p") == e["p"] and e["t"] - f["t"] < 0.15:
                    f["perfect"] = 1
                    break
            continue
        out.append(dict(e))
    for i, e in enumerate(out):
        e["_i"] = i

    touches = [e for e in out if e["k"] in TOUCH]

    def next_touch(after, not_by=None):
        for e in touches:
            if e["_i"] > after and (not_by is None or (e["s"], e["p"]) != not_by):
                return e
        return None

    for e in out:
        who = player(e["s"], e["p"])
        if who is None:
            continue
        kind = e["k"]

        if kind == "pass":
            nxt = next_touch(e["_i"], (e["s"], e["p"]))
            done = nxt is not None and nxt["s"] == e["s"] and nxt["t"] - e["t"] < 6.0
            e["out"] = "done" if done else "lost"
            who["pa_done" if done else "pa_lost"] += 1
            if e.get("volley"):
                # The game calls a lobbed pass a volley pass. (The report's own "lob" is only a lob hit
                # so far that its lift was capped, about one pass in a hundred.)
                who["pa_lob"] += 1
                who["pa_lob_done"] += 1 if done else 0
            length = math.hypot(e.get("tx", e["x"]) - e["x"], e.get("ty", e["y"]) - e["y"])
            direction = attack0 if e["s"] == 0 else -attack0
            who["pa_len"] += length
            who["pa_fwd"] += direction * (e.get("tx", e["x"]) - e["x"])
            if done:
                shot = nxt if nxt["k"] == "shot" else None
                if shot is None and nxt["k"] == "has":
                    after = next_touch(nxt["_i"])
                    if after is not None and after["k"] == "shot" and (after["s"], after["p"]) == (nxt["s"], nxt["p"]):
                        shot = after
                if shot is not None:
                    e["key"] = 1
                    who["pa_key"] += 1

        elif kind == "shot":
            saved = post = blocked = False
            result = None
            for f in out[e["_i"] + 1:]:
                if f["t"] - e["t"] > 4.0:
                    break
                k = f["k"]
                if k == "goal" and f.get("for") == e["s"]:
                    result = "goal"
                    break
                if k in ("save", "catch") and f["s"] != e["s"]:
                    saved = True
                elif k == "post":
                    post = True
                elif k == "shot":
                    break
                elif k in ("has", "pass"):
                    if f["s"] != e["s"] and f["p"] != 4 and f["t"] - e["t"] < 1.0:
                        blocked = True
                    break
            if result is None:
                result = "saved" if saved else "post" if post else "blocked" if blocked else "off"
            e["out"] = result
            who["sh_" + result] += 1
            direction = attack0 if e["s"] == 0 else -attack0
            who["sh_dist"] += math.hypot(direction * goal_x - e["x"], e["y"])
            who["sh_power"] += e.get("power", 0)
            if result in ("goal", "saved"):
                keeper = player(1 - e["s"], 4)
                if keeper is not None:
                    keeper["faced"] += 1
                    if result == "goal":
                        keeper["conceded"] += 1

        elif kind == "windup":
            # A wind-up the computer began: it became a shot, or a tackle broke it (the player was
            # floored, or an opponent had the ball next), or the player did something else with it.
            me = (e["s"], e["p"])
            result = None
            for f in out[e["_i"] + 1:]:
                if f["t"] - e["t"] > 1.6:
                    break
                mine = (f["s"], f["p"]) == me
                if f["k"] == "shot" and mine:
                    result = "shot"
                elif f["k"] == "floor" and (f.get("on_s"), f.get("on_p")) == me:
                    result = "broken"
                elif f["k"] == "has" and f["s"] != e["s"]:
                    result = "broken"
                elif not (mine and f["k"] in ("pass", "deke", "windup")):
                    continue
                break
            who["wu"] += 1
            if result is not None:
                who["wu_" + result] += 1

        elif kind == "try":
            me = (e["s"], e["p"])
            result = "missed"
            for f in out[e["_i"] + 1:]:
                if f["t"] - e["t"] > 0.9 or (f["k"] == "try" and (f["s"], f["p"]) == me):
                    break
                if (f["s"], f["p"]) != me:
                    continue
                if f["k"] == "shrug":
                    result = "ridden"
                    e["on_s"], e["on_p"], e["ball"] = f.get("on_s", -1), f.get("on_p", -1), 1
                elif f["k"] == "floor" and f.get("how") == e.get("how"):
                    if result == "ridden":
                        # Ridden, then the same tackle caught the player once the ball had gone.
                        e["late"] = 1
                        who["tk_late"] += 1
                        break
                    result = "landed"
                    e["on_s"], e["on_p"], e["ball"] = f.get("on_s", -1), f.get("on_p", -1), f.get("ball", 0)
                    if f.get("ball"):
                        who["tk_ball"] += 1
                        nxt = next_touch(f["_i"])
                        if nxt is not None and nxt["s"] == e["s"] and nxt["t"] - f["t"] < 4.0:
                            e["won"] = 1
                            who["tk_won"] += 1
                    break
            e["out"] = result
            who["tk_tries"] += 1
            who["tk_" + result] += 1

        elif kind == "has":
            who["touches"] += 1
            if e.get("how") == "intercept":
                who["intercepts"] += 1

        elif kind == "foul":
            victim = player(e.get("on_s", -1), e.get("on_p", -1))
            if victim is not None:
                victim["fouled"] += 1

    # The ball changing sides.
    previous = None
    for e in touches:
        if previous is not None and e["s"] != previous["s"]:
            winner = player(e["s"], e["p"])
            if winner is not None and e["k"] in ("has", "pass", "shot"):
                winner["won"] += 1
            loser = player(previous["s"], previous["p"])
            if loser is not None and previous["k"] == "has":
                tackled = False
                for f in out[previous["_i"] + 1:e["_i"]]:
                    if f["k"] == "floor" and (f.get("on_s"), f.get("on_p")) == (previous["s"], previous["p"]):
                        tackled = True
                    elif f["k"] == "steal" and f["s"] == e["s"]:
                        tackled = True
                loser["lost_tackle" if tackled else "lost_other"] += 1
                previous["lost"] = "tackle" if tackled else "other"
        previous = e

    for p in players.values():
        for k in ("sh_dist", "sh_power", "pa_len", "pa_fwd"):
            p[k] = round(p[k], 2)
    for e in out:
        del e["_i"]
    return out


# ---- playing -------------------------------------------------------------------------------------

def raw_path(folder, index):
    return os.path.join(folder, "raw", "%04d.txt" % index)


def play(job):
    """Run one match; returns its record, with "failed" set when there was no report."""
    spec, exe, data, folder, extra = job
    work = os.path.join(folder, "work", "m%04d" % spec["index"])
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(os.path.join(work, "user"))
    log = os.path.join(work, "log.txt")

    env = {k: v for k, v in os.environ.items() if not k.startswith("STRIKERS_")}
    env.update({
        "STRIKERS_DATA": data,
        "STRIKERS_USER_DIR": os.path.join(work, "user"),
        "STRIKERS_LOG": log,
        "STRIKERS_AUDIO": "0", "STRIKERS_NO_MOVIES": "1", "STRIKERS_DISCORD": "0", "STRIKERS_KEYBOARD": "0",
        "STRIKERS_NO_MESSAGEBOX": "1", "STRIKERS_FULLSCREEN": "0", "STRIKERS_WINDOW_SIZE": "320x240",
        # A small window that does not take the keyboard from whatever the owner is doing.
        "SDL_WINDOW_ACTIVATE_WHEN_SHOWN": "0",
        # As fast as the machine goes, each frame still one sixtieth of a second of the match.
        "STRIKERS_FPS_LIMIT": "0", "STRIKERS_FIXED_DT": "16.6833",
        "STRIKERS_BENCHMARK": "1", "STRIKERS_BENCHMARK_SECONDS": str(WALL_LIMIT),
        "STRIKERS_MATCH_REPORT": "1",
        "STRIKERS_SEED": str(spec["seed"]),
        "STRIKERS_TEAM1": spec["team1"], "STRIKERS_SIDEKICK1": spec["sidekick1"],
        "STRIKERS_TEAM2": spec["team2"], "STRIKERS_SIDEKICK2": spec["sidekick2"],
    })
    env.update(RULES)
    env.update(extra)      # the batch's own switches (drawing off), then what --set asked for

    started = time.time()
    record = dict(spec)
    try:
        process = subprocess.Popen([exe], cwd=os.path.dirname(exe), env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            process.wait(timeout=KILL_AFTER)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            record["failed"] = "did not quit in %d seconds" % KILL_AFTER
    except OSError as error:
        record["failed"] = "could not start: %s" % error

    lines = read_lines(log)
    report = parse_report(lines)
    record["wall"] = round(time.time() - started, 1)
    if report is None:
        record.setdefault("failed", "no report in the log")
        return record
    record.pop("failed", None)
    if report.get("format") not in FORMATS:
        record["failed"] = "the game wrote report format %s; this script reads %s" % (report.get("format"), FORMATS)
        return record
    record.update(report)

    # A player's class says who it is; check the game played what was asked.
    teams = [(record["players"][s * 5]["class"], record["players"][s * 5 + 1]["class"]) for s in (0, 1)]
    if teams != [(spec["team1"], spec["sidekick1"]), (spec["team2"], spec["sidekick2"])]:
        record["failed"] = "played %s, not what was asked" % (teams,)
        return record

    os.makedirs(os.path.join(folder, "raw"), exist_ok=True)
    path = raw_path(folder, spec["index"])
    with open(path + ".tmp", "w") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(path + ".tmp", path)
    derive(record, parse_plays(lines))
    shutil.rmtree(work, ignore_errors=True)
    return record


def fingerprint(path):
    digest = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def git(*args):
    """A git answer about this script's repository, or "" when there is none."""
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        return subprocess.run(["git", "-C", here] + list(args), capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


# ---- adding up ---------------------------------------------------------------------------------

def side_of(match, side):
    """A side's fielders added up, with its result and what its goalie faced."""
    total = {k: 0 for k in COUNTED}
    for p in match["players"]:
        if p["side"] == side:
            if p["slot"] < 4:
                for k in COUNTED:
                    total[k] += p.get(k, 0)
            else:
                for k in ("saves", "catches", "faced", "conceded"):
                    total[k] += p.get(k, 0)
    mine, theirs = match["score%d" % side], match["score%d" % (1 - side)]
    total["goals_for"] = mine
    total["goals_against"] = theirs
    total["points"] = 1.0 if mine > theirs else 0.5 if mine == theirs else 0.0
    total["win"] = 1 if mine > theirs else 0
    total["draw"] = 1 if mine == theirs else 0
    total["loss"] = 1 if mine < theirs else 0
    return total


class Group:
    """Rows added together under one name."""

    def __init__(self):
        self.n = 0
        self.sum = {}
        self.squares = {}
        self.points = []

    def add(self, row):
        self.n += 1
        for k, v in row.items():
            if isinstance(v, (int, float)):
                self.sum[k] = self.sum.get(k, 0) + v
                self.squares[k] = self.squares.get(k, 0) + v * v
        if "points" in row:
            self.points.append(row["points"])

    def per(self, key):
        return self.sum.get(key, 0) / self.n if self.n else 0.0

    def error(self, key):
        """One standard error of per(key)."""
        if self.n < 2:
            return 0.0
        mean = self.per(key)
        var = (self.squares.get(key, 0) - self.n * mean * mean) / (self.n - 1)
        return math.sqrt(max(var, 0.0) / self.n)

    def ratio(self, top, bottom):
        if isinstance(bottom, (list, tuple)):
            b = sum(self.sum.get(k, 0) for k in bottom)
        else:
            b = self.sum.get(bottom, 0)
        return self.sum.get(top, 0) / b if b else 0.0

    def win_rate(self):
        return 100.0 * sum(self.points) / len(self.points) if self.points else 0.0

    def win_error(self):
        """One standard error of the win rate, in points of a percent."""
        n = len(self.points)
        if n < 2:
            return 0.0
        mean = sum(self.points) / n
        var = sum((p - mean) ** 2 for p in self.points) / (n - 1)
        return 100.0 * math.sqrt(var / n)


def combo_name(captain, sidekick):
    return "%s + %s" % (NAMES.get(captain, captain), NAMES.get(sidekick, sidekick))


def collect(matches):
    """Every table's groups from a batch's finished matches."""
    done = [m for m in matches if "failed" not in m]
    tables = {"captain_team": {}, "sidekick_team": {}, "combo_team": {}, "captain_player": {}, "sidekick_player": {},
              "home_away": {}, "stat": {s: {} for s in STATS}}

    def group(table, name):
        return table.setdefault(name, Group())

    for m in done:
        for side in (0, 1):
            team = side_of(m, side)
            captain = m["team%d" % (side + 1)]
            sidekick = m["sidekick%d" % (side + 1)]
            group(tables["captain_team"], captain).add(team)
            group(tables["sidekick_team"], sidekick).add(team)
            group(tables["combo_team"], combo_name(captain, sidekick)).add(team)
            group(tables["home_away"], "home (side 0)" if side == 0 else "away (side 1)").add(team)
        for p in m["players"]:
            if p["slot"] >= 4:
                continue
            row = {k: p.get(k, 0) for k in COUNTED}
            if p["slot"] == 0:
                group(tables["captain_player"], p["class"]).add(row)
            else:
                group(tables["sidekick_player"], p["class"]).add(row)
            for s in STATS:
                group(tables["stat"][s], p[s]).add(row)

    overall = {
        "matches": len(done),
        "failed": len(matches) - len(done),
        "goals": sum(m["score0"] + m["score1"] for m in done) / len(done) if done else 0.0,
        "draws": 100.0 * sum(1 for m in done if m["score0"] == m["score1"]) / len(done) if done else 0.0,
        "overtime": 100.0 * sum(1 for m in done if m.get("overtime")) / len(done) if done else 0.0,
        "capped": sum(1 for m in done if m.get("capped")),
    }
    return tables, overall


def fielders(matches, key):
    """The fielders of a batch's finished matches in groups; key(player) names the group, None leaves it out."""
    groups = {}
    for m in matches:
        if "failed" in m:
            continue
        for p in m["players"]:
            if p["slot"] >= 4:
                continue
            name = key(p)
            if name is not None:
                groups.setdefault(name, Group()).add({k: p.get(k, 0) for k in COUNTED})
    return groups


def stats_of(matches):
    """Each character's five stats as a batch played them."""
    found = {}
    for m in matches:
        if "failed" not in m:
            for p in m["players"]:
                if p["slot"] < 4:
                    found[p["class"]] = [p[s] for s in STATS]
    return found


def rules_of(matches):
    """The rules a batch's matches report, in words."""
    for m in matches:
        if "failed" not in m:
            level = ["training", "rookie", "professional", "superstar", "legend"]
            skill = m.get("skill", -1)
            return "%s computer players, items %s, Super Strikes %s, Bowser %s" % (
                level[skill] if 0 <= skill < len(level) else "skill %s" % skill,
                "on" if m.get("items") else "off", "on" if m.get("super_strikes") else "off", "on" if m.get("bowser") else "off")
    return "no matches"


def table(title, header, rows):
    widths = [max(len(str(r[i])) for r in [header] + rows) for i in range(len(header))]
    out = [title, "  " + "  ".join(str(h).ljust(w) if i == 0 else str(h).rjust(w) for i, (h, w) in enumerate(zip(header, widths)))]
    for r in rows:
        out.append("  " + "  ".join(str(c).ljust(w) if i == 0 else str(c).rjust(w) for i, (c, w) in enumerate(zip(r, widths))))
    return "\n".join(out) + "\n"


SHOT_OUTCOMES = ["sh_goal", "sh_saved", "sh_post", "sh_blocked", "sh_off"]

TEAM_HEADER = ["", "games", "win rate", "W-D-L", "goals for", "against", "shots", "chance/shot", "scored/shot", "on target",
               "possession s", "passes", "completed", "key", "perfect", "tackles", "landed", "won ball", "lost ball",
               "floored", "saved"]


def team_rows(groups, order):
    rows = []
    for name in order:
        g = groups.get(name)
        if g is None:
            continue
        rows.append([name, g.n, "%.0f%% +-%.0f" % (g.win_rate(), g.win_error()),
                     "%d-%d-%d" % (g.sum.get("win", 0), g.sum.get("draw", 0), g.sum.get("loss", 0)),
                     "%.2f" % g.per("goals_for"), "%.2f" % g.per("goals_against"),
                     "%.1f" % g.per("shots"), "%.1f%%" % (100.0 * g.ratio("chance", "shots")),
                     "%.1f%%" % (100.0 * g.ratio("goals", "shots")),
                     "%.0f%%" % (100.0 * (g.sum.get("sh_goal", 0) + g.sum.get("sh_saved", 0)) / max(1, sum(g.sum.get(k, 0) for k in SHOT_OUTCOMES))),
                     "%.0f" % g.per("possession"), "%.1f" % g.per("passes_all"),
                     "%.0f%%" % (100.0 * g.ratio("pa_done", ["pa_done", "pa_lost"])), "%.2f" % g.per("pa_key"),
                     "%.2f" % g.per("perfect_passes"),
                     "%.1f" % g.per("tk_tries"), "%.0f%%" % (100.0 * g.ratio("tk_landed", "tk_tries")), "%.1f" % g.per("tk_won"),
                     "%.1f" % (g.per("lost_tackle") + g.per("lost_other")), "%.1f" % g.per("knocked_down"),
                     "%.0f%%" % (100.0 * (1.0 - g.ratio("conceded", "faced"))) if g.sum.get("faced") else "-"])
    return rows


PLAYER_HEADER = ["", "player-games", "goals", "shots", "chance/shot", "scored/shot", "on target", "from", "assists", "key",
                 "passes", "completed", "perfect", "touches", "possession s", "dekes", "came off"]

BODY_HEADER = ["", "player-games", "tackles", "landed", "on the ball", "won ball", "ridden", "missed", "rode a tackle",
               "dodged a tackle", "floored", "down s", "lost to tackle", "lost other", "won back", "fouls", "distance", "in attack"]


def player_rows(groups, order):
    rows = []
    for name in order:
        g = groups.get(name)
        if g is None:
            continue
        shots = max(1, sum(g.sum.get(k, 0) for k in SHOT_OUTCOMES))
        rows.append([name, g.n, "%.2f" % g.per("goals"), "%.2f" % g.per("shots"),
                     "%.1f%%" % (100.0 * g.ratio("chance", "shots")), "%.1f%%" % (100.0 * g.ratio("goals", "shots")),
                     "%.0f%%" % (100.0 * (g.sum.get("sh_goal", 0) + g.sum.get("sh_saved", 0)) / shots),
                     "%.1f" % (g.sum.get("sh_dist", 0) / shots),
                     "%.2f" % g.per("assists"), "%.2f" % g.per("pa_key"), "%.1f" % g.per("passes_all"),
                     "%.0f%%" % (100.0 * g.ratio("pa_done", ["pa_done", "pa_lost"])), "%.2f" % g.per("perfect_passes"),
                     "%.1f" % g.per("touches"), "%.1f" % g.per("possession"), "%.2f" % g.per("dekes"),
                     "%.0f%%" % (100.0 * g.ratio("deke_boosts", "dekes"))])
    return rows


def body_rows(groups, order):
    rows = []
    for name in order:
        g = groups.get(name)
        if g is None:
            continue
        time_on = g.sum.get("t_def", 0) + g.sum.get("t_mid", 0) + g.sum.get("t_att", 0)
        rows.append([name, g.n, "%.2f" % g.per("tk_tries"), "%.0f%%" % (100.0 * g.ratio("tk_landed", "tk_tries")),
                     "%.2f" % g.per("tk_ball"), "%.2f" % g.per("tk_won"), "%.2f" % g.per("tk_ridden"),
                     "%.2f" % g.per("tk_missed"), "%.2f" % g.per("shrugs"), "%.2f" % g.per("dodges"), "%.2f" % g.per("knocked_down"),
                     "%.1f" % g.per("t_down"), "%.2f" % g.per("lost_tackle"), "%.2f" % g.per("lost_other"),
                     "%.2f" % g.per("won"), "%.2f" % g.per("fouls"), "%.0f" % g.per("distance"),
                     "%.0f%%" % (100.0 * g.sum.get("t_att", 0) / time_on if time_on else 0.0)])
    return rows


def summary(label, batch):
    tables, overall = collect(batch["matches"])
    out = []
    out.append("Batch '%s'%s: %d matches finished, %d failed. Settings: %s" %
               (label, " (%s)" % batch["title"] if batch.get("title") else "", overall["matches"], overall["failed"],
                batch.get("settings") or "none"))
    out.append("Rules: %s. Built from commit %s%s, played %s." %
               (rules_of(batch["matches"]), batch.get("commit") or "unknown", " with changes not yet committed" if batch.get("dirty") else "",
                batch.get("created", "?")))
    pair_count = len(COMBOS) * (len(COMBOS) - 1) // 2
    if batch.get("pair"):
        out.append("Head to head only, %s vs %s." % tuple(batch["pair"]))
    elif overall["matches"] and not overall["failed"] and overall["matches"] % (2 * pair_count) == 0:
        out.append("Matches per pairing: %d, split equally home and away." % (overall["matches"] // pair_count))
    out.append("Goals a match %.2f, draws %.0f%%, went to sudden death %.0f%%, stopped level after extra time %d.\n" %
               (overall["goals"], overall["draws"], overall["overtime"], overall["capped"]))
    out.append("Everything is an average for one match unless it says otherwise. 'win rate' counts a draw as half a win;")
    out.append("the +- after it is one standard error, so two win rates closer than about three of those are not")
    out.append("telling you anything yet. 'chance/shot' is the average chance the game gave a shot of beating the")
    out.append("goalie; 'scored/shot' is goals for every such shot; 'on target' is shots that scored or were saved.")
    out.append("'completed' is passes a team-mate touched next; a 'key' pass is one whose receiver shot. 'tackles' are")
    out.append("body checks and slides begun, 'landed' the share that floored someone, 'won ball' those that floored")
    out.append("the player with the ball and got it; 'ridden' came to nothing against the carrier, who shrugged it off")
    out.append("('rode a tackle', by Strength) or beat it with a deke ('dodged a tackle', by Skill). 'lost ball' is")
    out.append("the ball going to the other team from a player's feet. 'saved' is the goalie's share of shots on target.\n")
    out.append(table("TEAMS, BY CAPTAIN (the captain and three sidekicks together)", TEAM_HEADER,
                     team_rows(tables["captain_team"], CAPTAINS)))
    out.append(table("TEAMS, BY SIDEKICK", TEAM_HEADER, team_rows(tables["sidekick_team"], SIDEKICKS)))
    best = sorted(tables["combo_team"], key=lambda name: -tables["combo_team"][name].win_rate())
    out.append(table("TEAMS, EVERY CAPTAIN WITH EVERY SIDEKICK, BEST FIRST", TEAM_HEADER, team_rows(tables["combo_team"], best)))
    out.append(table("HOME AND AWAY (a check on the test itself: these should be about even)", TEAM_HEADER,
                     team_rows(tables["home_away"], ["home (side 0)", "away (side 1)"])))
    out.append(table("THE CAPTAIN ALONE: WITH THE BALL", PLAYER_HEADER, player_rows(tables["captain_player"], CAPTAINS)))
    out.append(table("THE CAPTAIN ALONE: WITHOUT IT", BODY_HEADER, body_rows(tables["captain_player"], CAPTAINS)))
    out.append(table("ONE SIDEKICK (the average of the three): WITH THE BALL", PLAYER_HEADER,
                     player_rows(tables["sidekick_player"], SIDEKICKS)))
    out.append(table("ONE SIDEKICK (the average of the three): WITHOUT IT", BODY_HEADER,
                     body_rows(tables["sidekick_player"], SIDEKICKS)))
    who = stats_of(batch["matches"])
    if len(set(tuple(v) for v in who.values())) > 1:
        out.append("The tables below pool every fielder with the same number in a stat. Read them with care: captains")
        out.append("shoot more and better than sidekicks whatever their stats, so a row that is mostly captains looks")
        out.append("better at shooting than its stat explains. `compare` against a batch played with")
        out.append("STRIKERS_CHARACTER_ROLES=0 is the fair way to see what a stat did.\n")
        for i, s in enumerate(STATS):
            for header, make in ((PLAYER_HEADER, player_rows), (BODY_HEADER, body_rows)):
                rows = make(tables["stat"][s], [1, 2, 3, 4, 5])
                for row in rows:
                    row[0] = "%d  %s" % (row[0], " ".join(sorted(c for c in who if who[c][i] == row[0])))
                out.append(table("EVERY FIELDER, BY %s" % s.upper(), header, rows))
    return "\n".join(out)


def compare(label_a, a, label_b, b):
    if a.get("pair") != b.get("pair"):
        sys.exit("Compare a head-to-head test only with another test of the same pairing.")
    ta, oa = collect(a["matches"])
    tb, ob = collect(b["matches"])
    out = ["'%s' (%d matches, settings: %s)  ->  '%s' (%d matches, settings: %s)" %
           (label_a, oa["matches"], a.get("settings") or "none", label_b, ob["matches"], b.get("settings") or "none")]
    out.append("Rules: %s  ->  %s" % (rules_of(a["matches"]), rules_of(b["matches"])))

    same = total = 0
    by_index = {m["index"]: m for m in b["matches"] if "failed" not in m}
    for m in a["matches"]:
        other = by_index.get(m["index"])
        if "failed" in m or other is None:
            continue
        total += 1
        if (m["score0"], m["score1"], m["time"]) == (other["score0"], other["score1"], other["time"]):
            same += 1
    out.append("Matches both batches played: %d. Ended exactly the same in both: %d." % (total, same))
    out.append("Goals a match %.2f -> %.2f. Draws %.0f%% -> %.0f%%.\n" % (oa["goals"], ob["goals"], oa["draws"], ob["draws"]))
    out.append("A * marks a win rate that moved by more than twice the noise in the two batches together.\n")

    def rows(ga, gb, order):
        result = []
        for name in order:
            x, y = ga.get(name), gb.get(name)
            if x is None or y is None:
                continue
            change = y.win_rate() - x.win_rate()
            noise = math.sqrt(x.win_error() ** 2 + y.win_error() ** 2)
            mark = " *" if noise > 0 and abs(change) > 2 * noise else ""
            result.append([name, "%.0f%% -> %.0f%% (%+.0f)%s" % (x.win_rate(), y.win_rate(), change, mark),
                           "%.2f -> %.2f" % (x.per("goals_for"), y.per("goals_for")),
                           "%.2f -> %.2f" % (x.per("goals_against"), y.per("goals_against")),
                           "%.1f -> %.1f" % (x.per("shots"), y.per("shots")),
                           "%.1f%% -> %.1f%%" % (100 * x.ratio("chance", "shots"), 100 * y.ratio("chance", "shots")),
                           "%.0f -> %.0f" % (x.per("possession"), y.per("possession")),
                           "%.0f%% -> %.0f%%" % (100 * x.ratio("pa_done", ["pa_done", "pa_lost"]), 100 * y.ratio("pa_done", ["pa_done", "pa_lost"])),
                           "%.1f -> %.1f" % (x.per("tk_won"), y.per("tk_won")),
                           "%.1f -> %.1f" % (x.per("knocked_down"), y.per("knocked_down"))])
        return result

    header = ["", "win rate", "goals for", "against", "shots", "chance/shot", "possession s", "passes completed", "won ball",
              "floored"]
    out.append(table("TEAMS, BY CAPTAIN", header, rows(ta["captain_team"], tb["captain_team"], CAPTAINS)))
    out.append(table("TEAMS, BY SIDEKICK", header, rows(ta["sidekick_team"], tb["sidekick_team"], SIDEKICKS)))
    out.append(table("TEAMS, EVERY CAPTAIN WITH EVERY SIDEKICK", header,
                     rows(ta["combo_team"], tb["combo_team"], [combo_name(c, s) for c, s in COMBOS])))

    # The players themselves. A character's line compares it with itself in the other batch, so what
    # shows is what its stats did, not what kind of player it is.
    who = stats_of(b["matches"])
    columns = [("goals", "goals"), ("shots", "shots"), ("chance/shot", ("chance", "shots")), ("scored/shot", ("goals", "shots")),
               ("passes", "passes_all"), ("completed", ("pa_done", "passes_all")), ("key", "pa_key"), ("perfect", "perfect_passes"),
               ("possession s", "possession"), ("tackles", "tk_tries"), ("landed", ("tk_landed", "tk_tries")),
               ("won ball", "tk_won"), ("ridden", "tk_ridden"), ("rode a tackle", "shrugs"), ("dodged a tackle", "dodges"),
               ("dekes", "dekes"), ("floored", "knocked_down"),
               ("down s", "t_down"), ("lost ball", "lost_tackle"), ("distance", "distance")]

    def cell(x, y, what):
        if isinstance(what, tuple):
            return "%.1f%% -> %.1f%%" % (100 * x.ratio(*what), 100 * y.ratio(*what))
        change = y.per(what) - x.per(what)
        noise = math.sqrt(x.error(what) ** 2 + y.error(what) ** 2)
        return "%.2f -> %.2f%s" % (x.per(what), y.per(what), " *" if noise > 0 and abs(change) > 2 * noise else "")

    def player_table(title, key, order, name):
        ga, gb = fielders(a["matches"], key), fielders(b["matches"], key)
        body = [[name(k), gb[k].n] + [cell(ga[k], gb[k], what) for _, what in columns]
                for k in order if k in ga and k in gb]
        if body:
            out.append(table(title, ["", "player-games"] + [c for c, _ in columns], body))

    def with_stats(c):
        return "%s  %s" % (c, " ".join(str(v) for v in who.get(c, [])))

    out.append("Each player below is set against the same character in the other batch. The five numbers after a")
    out.append("name are its speed, shooting, passing, skill and strength in '%s'. A * marks an average that moved" % label_b)
    out.append("by more than twice its noise. 'ridden' is this player's tackles coming to nothing against the carrier,")
    out.append("'rode a tackle' is this player shrugging off someone else's, 'dodged a tackle' beating one with a deke.\n")
    player_table("THE CAPTAIN ALONE", lambda p: p["class"] if p["slot"] == 0 else None, CAPTAINS, with_stats)
    player_table("ONE SIDEKICK (the average of the three)", lambda p: p["class"] if p["slot"] > 0 else None, SIDEKICKS, with_stats)
    for i, s in enumerate(STATS):
        if len(set(v[i] for v in who.values())) > 1:
            player_table("EVERY FIELDER, BY %s IN '%s'" % (s.upper(), label_b),
                         lambda p, i=i: who[p["class"]][i] if p["class"] in who else None, [1, 2, 3, 4, 5],
                         lambda level, i=i: "%d  %s" % (level, " ".join(sorted(c for c in who if who[c][i] == level))))
    out.extend(worth(label_a, a, ta["combo_team"], label_b, b, tb["combo_team"]))
    return "\n".join(out)


def least_squares(rows, ys):
    """The weights that best turn each row into its y. A whisker of ridge keeps columns that always move together finite."""
    n = len(rows[0])
    m = [[sum(r[i] * r[j] for r in rows) + (1e-6 if i == j else 0.0) for j in range(n)] + [sum(r[i] * y for r, y in zip(rows, ys))]
         for i in range(n)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda k: abs(m[k][i]))
        m[i], m[pivot] = m[pivot], m[i]
        for k in range(n):
            if k != i:
                f = m[k][i] / m[i][i]
                m[k] = [x - f * y for x, y in zip(m[k], m[i])]
    return [m[i][n] / m[i][i] for i in range(n)]


def worth(label_a, a, teams_a, label_b, b, teams_b):
    """What a point of each stat was worth between two batches: a fit over the teams both played.

    A team's change in win rate is set against the points its four fielders gained or lost. Every character's
    points add up to the same total, so only the differences between stats can be told: each figure is a stat
    against the average stat. A balanced game has them all near nothing."""
    sa, sb = stats_of(a["matches"]), stats_of(b["matches"])
    gained = {c: [sb[c][i] - sa[c][i] for i in range(len(STATS))] for c in sb if c in sa}
    if not any(any(v) for v in gained.values()):
        return []
    rows_all, rows_cap, wins, goals = [], [], [], []
    for captain, sidekick in COMBOS:
        x, y = teams_a.get(combo_name(captain, sidekick)), teams_b.get(combo_name(captain, sidekick))
        if x is None or y is None or captain not in gained or sidekick not in gained:
            continue
        rows_all.append([gained[captain][i] + 3 * gained[sidekick][i] for i in range(len(STATS))])
        rows_cap.append(gained[captain] + gained[sidekick])
        wins.append(y.win_rate() - x.win_rate())
        goals.append(y.per("goals_for") - y.per("goals_against") - x.per("goals_for") + x.per("goals_against"))
    if len(rows_all) < 8:
        return []

    def centred(values):
        mean = sum(values) / len(values)
        return [v - mean for v in values]

    fielder_w, fielder_g = centred(least_squares(rows_all, wins)), centred(least_squares(rows_all, goals))
    split = least_squares(rows_cap, wins)
    captain_w = centred(split[:len(STATS)])
    left = [w - sum(f * v for f, v in zip(fielder_w, r)) for r, w in zip(rows_all, wins)]
    spread = math.sqrt(sum(v * v for v in left) / len(left))
    body = [[s, "%+.1f" % fielder_w[i], "%+.3f" % fielder_g[i], "%+.1f" % (4 * fielder_w[i]), "%+.1f" % captain_w[i]] for i, s in enumerate(STATS)]
    out = [table("WHAT A POINT OF EACH STAT WAS WORTH, '%s' -> '%s'" % (label_a, label_b),
                 ["", "win rate, one fielder", "goal difference", "win rate, all four", "the captain alone"], body)]
    out.append("Each figure is a point of that stat against a point of the average stat, fitted over %d teams: the first" % len(rows_all))
    out.append("two columns for a point on any one fielder, the third for a point on all four, the last for the captain's")
    out.append("points fitted apart from the sidekicks'. A balanced game has every figure near nothing. What the fit")
    out.append("does not explain is %.1f win-rate points a team.\n" % spread)
    return out


# ---- files -------------------------------------------------------------------------------------

def batch_path(out, label):
    return os.path.join(out, label)


def load(out, label, must=True):
    folder = batch_path(out, label)
    path = os.path.join(folder, "matches.json")
    if not os.path.exists(path):
        if must:
            sys.exit("No batch called '%s' in %s." % (label, out))
        return None
    with open(path, "r") as f:
        batch = json.load(f)
    if batch.get("schedule") == SCHEDULE and batch.get("derive") != DERIVE:
        # Counted by an older derive(): count again from what the game wrote.
        for m in batch["matches"]:
            if "failed" not in m:
                derive(m, parse_plays(read_lines(raw_path(folder, m["index"]))))
        batch["derive"] = DERIVE
        save(out, label, batch)
    return batch


def verify(folder, reference):
    """Require the same fixtures, complete reports, plays and recordings. Ignore line endings."""
    def fixtures(path):
        data = read_json(os.path.join(path, "matches.json"))
        if not data or not data.get("matches"):
            sys.exit("Missing or empty batch in %s." % path)
        games = data["matches"]
        if any("failed" in game for game in games):
            sys.exit("Cannot verify a batch with failed matches.")
        fields = ("index", "seed", "team1", "sidekick1", "team2", "sidekick2")
        return sorted(tuple(m[k] for k in fields) for m in games)

    expected = fixtures(reference)
    if fixtures(folder) != expected:
        sys.exit("The two batches do not have the same matches and seeds.")
    for index, seed, *_ in expected:
        actual = read_lines(raw_path(folder, index))
        original = read_lines(raw_path(reference, index))
        if not parse_report(original) or original != actual:
            sys.exit("Match %d (seed %d) differs or has a missing report." % (index, seed))
    print("%d matches verified. All saved report, play and track lines agree." % len(expected))


# ---- progress ----------------------------------------------------------------------------------
# A run writes OUT/progress/LABEL.json after every match; `queue` plays several batches one after
# another and lists them in OUT/progress/queue.json; `progress` draws both as bars.

def progress_note(out, label, **fields):
    folder = os.path.join(out, "progress")
    os.makedirs(folder, exist_ok=True)
    temp = os.path.join(folder, label + ".json.tmp")
    # Never worth stopping a run for: on Windows the file cannot be replaced at the moment
    # `progress --watch` is reading it, which is what stopped five runs on 2026-12-14.
    for attempt in range(5):
        try:
            with open(temp, "w") as f:
                json.dump(dict(fields, label=label, updated=time.time()), f)
            os.replace(temp, os.path.join(folder, label + ".json"))
            return
        except OSError:
            time.sleep(0.05)


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def span(seconds):
    minutes = int(round(seconds / 60.0))
    if minutes < 1:
        return "under a minute"
    return "%d min" % minutes if minutes < 60 else "%d h %02d min" % (minutes // 60, minutes % 60)


def bar(done, total, width=24):
    filled = int(round(width * done / float(total))) if total else 0
    return "[" + "#" * filled + "." * (width - filled) + "]"


def progress_lines(out):
    folder = os.path.join(out, "progress")
    queue = read_json(os.path.join(folder, "queue.json"))
    runs = []
    if queue:
        for item in queue["runs"]:
            note = read_json(os.path.join(folder, item["label"] + ".json"))
            if note and note["updated"] < queue["started"]:
                note = None                                   # left by an earlier run of the same label
            runs.append(dict(item, **(note or {"state": "waiting", "played": 0, "failed": 0})))
    else:
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            note = read_json(os.path.join(folder, name)) if name.endswith(".json") and name != "queue.json" else None
            if note and time.time() - note["updated"] < 12 * 3600:
                runs.append(note)
    if not runs:
        return ["No runs to show."], True

    total = sum(r["total"] for r in runs)
    played = sum(r["played"] for r in runs)
    failed = sum(r["failed"] for r in runs)
    rates = [r["seconds"] / r["played"] for r in runs if r.get("played") and r.get("seconds")]
    rate = sum(rates) / len(rates) if rates else None
    states = [r["state"] for r in runs]
    lines = ["Strikers match lab: %d runs. %d finished, %d playing, %d waiting." % (
        len(runs), states.count("done"), states.count("playing"), states.count("waiting")), ""]
    left = "about %s left" % span((total - played) * rate) if rate and played < total else ""
    lines.append("%-8s %-26s %s %5d of %-5d %2d failed   %s" % ("all", "", bar(played, total), played, total, failed, left))
    lines.append("")
    width = max(len(r["label"]) for r in runs)
    for r in runs:
        if r["state"] == "done":
            tail = "took %s" % span(r.get("seconds", 0))
        elif r["state"] == "playing":
            own = r["seconds"] / r["played"] if r.get("played") and r.get("seconds") else rate
            tail = "about %s left" % span((r["total"] - r["played"]) * own) if own else "starting"
            if time.time() - r["updated"] > 300:
                tail += " (no news for %s: stopped?)" % span(time.time() - r["updated"])
        else:
            tail = ""
        lines.append("%-8s %-*s %s %5d of %-5d %2d failed   %s" % (r["state"], max(26, width), r["label"], bar(r["played"], r["total"]),
                                                              r["played"], r["total"], r["failed"], tail))
    return lines, all(s == "done" for s in states)


def progress(args):
    while True:
        lines, over = progress_lines(args.out)
        if args.watch:
            sys.stdout.write("\x1b[H\x1b[J")
        print("\n".join(lines), flush=True)
        if not args.watch or over:
            break
        time.sleep(2)


def queue(args):
    plan = read_json(args.file)
    if not plan:
        sys.exit("Cannot read %s." % args.file)
    runs = []
    for item in plan:
        games = games_per_team(item.get("games"), item.get("per_pair"))
        pair = matchup(item.get("pair"), item.get("per_pair"))
        total = item["per_pair"] if pair else games * (len(COMBOS) // 2)
        runs.append({"label": item["label"], "total": min(item.get("limit") or total, total)})
    folder = os.path.join(args.out, "progress")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "queue.json"), "w") as f:
        json.dump({"started": time.time(), "runs": runs}, f)
    for item in plan:
        command = [sys.executable, os.path.abspath(__file__), "--exe", item.get("exe", args.exe), "--data", args.data, "--out", args.out,
                   "run", item["label"], "--jobs", str(item.get("jobs", args.jobs))]
        if item.get("headless"):
            command.append("--headless")
        if item.get("pair"):
            command += ["--pair", *item["pair"]]
        if "per_pair" in item:
            command += ["--per-pair", str(item["per_pair"])]
        elif "games" in item:
            command += ["--games", str(item["games"])]
        for key in ("title", "note", "limit"):
            if item.get(key):
                command += ["--" + key, str(item[key])]
        for setting in item.get("set", []):
            command += ["--set", setting]
        print("==== %s" % item["label"], flush=True)
        code = subprocess.call(command)
        print("==== %s ended with %d" % (item["label"], code), flush=True)


def save(out, label, batch):
    folder = batch_path(out, label)
    os.makedirs(folder, exist_ok=True)
    temp = os.path.join(folder, "matches.json.tmp")
    with open(temp, "w") as f:
        # Use the fast encoder per match without allocating a second batch-sized string.
        f.write("{")
        for k, v in batch.items():
            if k != "matches":
                f.write(json.dumps(k) + ": " + json.dumps(v) + ", ")
        f.write('"matches": [')
        for i, match in enumerate(batch["matches"]):
            if i:
                f.write(", ")
            f.write(json.dumps(match))
        f.write("]}")
    os.replace(temp, os.path.join(folder, "matches.json"))


def write_tables(out, label, batch):
    folder = batch_path(out, label)
    done = [m for m in batch["matches"] if "failed" not in m]
    match_fields = ["index", "week", "seed", "team1", "sidekick1", "team2", "sidekick2", "score0", "score1", "time",
                    "duration", "overtime", "capped", "roles", "skill", "items", "super_strikes", "bowser", "goalie0",
                    "goalie1", "wall"]
    with open(os.path.join(folder, "matches.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(match_fields)
        for m in done:
            w.writerow([m.get(k, "") for k in match_fields])
    player_fields = ["side", "slot", "class"] + STATS + COUNTED
    with open(os.path.join(folder, "players.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["match"] + player_fields)
        for m in done:
            for p in m["players"]:
                w.writerow([m["index"]] + [p.get(k, "") for k in player_fields])
    with open(os.path.join(folder, "summary.txt"), "w") as f:
        f.write(summary(label, batch))


def run(args):
    if not args.exe or not os.path.isfile(args.exe):
        sys.exit("The built game was not found; give --exe or set STRIKERS_STATS_EXE.")
    if not args.data or not os.path.isfile(args.data):
        sys.exit("The disc image was not found; give --data or set STRIKERS_DATA.")

    if args.jobs < 1 or args.limit < 0:
        sys.exit("--jobs must be positive and --limit cannot be negative.")
    extra = {}
    for item in args.set or []:
        if "=" not in item:
            sys.exit("--set wants NAME=VALUE, not '%s'." % item)
        name, value = item.split("=", 1)
        extra[name] = value
    if args.headless:
        if extra.get("STRIKERS_BACKEND", "null") != "null":
            sys.exit("--headless requires the null backend.")
        extra.update(SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software")
    settings = " ".join("%s=%s" % kv for kv in sorted(extra.items()))

    games = games_per_team(args.games, args.per_pair)
    pair = matchup(args.pair, args.per_pair)
    plan = schedule(games, pair)
    if args.limit:
        plan = plan[:args.limit]
    folder = batch_path(args.out, args.label)
    built = {"md5": fingerprint(args.exe), "size": os.path.getsize(args.exe),
             "built": time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(args.exe)))}
    batch = {"label": args.label, "title": args.title or args.label, "note": args.note or "",
             "created": time.strftime("%Y-%m-%d %H:%M"), "settings": settings, "schedule": SCHEDULE, "format": FORMATS[-1],
             "derive": DERIVE, "games": games, "exe": built, "commit": git("rev-parse", "--short", "HEAD"),
             "dirty": bool(git("status", "--porcelain", "--untracked-files=no")), "matches": []}

    if pair:
        batch.update(pair=pair, games=args.per_pair)
    finished = {}
    if os.path.exists(os.path.join(folder, "matches.json")) and not args.fresh:
        old = load(args.out, args.label)
        if old.get("schedule") != SCHEDULE:
            sys.exit("Batch '%s' was played on an older list of matches. Use another label, or --fresh to replace it."
                     % args.label)
        if old.get("pair") != pair:
            sys.exit("This label has a different matchup or league schedule. Use another label.")
        if old.get("settings", "") != settings:
            sys.exit("Batch '%s' was played with different settings (%s). Use another label, or --fresh to replace it."
                     % (args.label, old.get("settings") or "none"))
        if old.get("exe", {}).get("md5") != built["md5"]:
            sys.exit("The game has been rebuilt since batch '%s' was played, and a batch is one version of the game. "
                     "Use another label for the new version, or --fresh to replace this one." % args.label)
        finished = {m["index"]: m for m in old["matches"] if "failed" not in m}
        for key in ("title", "note", "created", "commit", "dirty"):
            batch[key] = old.get(key, batch[key])
        if args.title:
            batch["title"] = args.title
        if args.note:
            batch["note"] = args.note
        batch["games"] = max(batch["games"], old.get("games", 0))
    elif args.fresh:
        if os.path.isdir(os.path.join(folder, "raw")):
            shutil.rmtree(os.path.join(folder, "raw"))
    elif os.path.isdir(os.path.join(folder, "raw")) and os.listdir(os.path.join(folder, "raw")):
        sys.exit("Reports exist without a build fingerprint. Use a new label to keep those reports separate.")

    # A match whose report is kept but which is not in the batch (the run was stopped before it was
    # written down) is read again, not played again.
    kept = 0
    if finished or os.path.exists(os.path.join(folder, "matches.json")):
        for m in plan:
            path = raw_path(folder, m["index"])
            if m["index"] in finished or args.fresh or not os.path.exists(path):
                continue
            lines = read_lines(path)
            report = parse_report(lines)
            if report is None or report.get("format") not in FORMATS:
                continue
            record = dict(m, wall=0.0, **report)
            teams = [(record["players"][s * 5]["class"], record["players"][s * 5 + 1]["class"]) for s in (0, 1)]
            if teams != [(m["team1"], m["sidekick1"]), (m["team2"], m["sidekick2"])]:
                continue
            derive(record, parse_plays(lines))
            finished[m["index"]] = record
            kept += 1
    if kept:
        print("%d matches read again from their kept reports." % kept, flush=True)

    todo = [m for m in plan if m["index"] not in finished]
    print("%d matches to play (%d already done), %d at a time." % (len(todo), len(plan) - len(todo), args.jobs), flush=True)

    results = dict(finished)
    # Save the build and settings before the first match, so even an early interruption
    # can recover the individually saved reports without mixing builds.
    if todo and (args.fresh or not os.path.exists(os.path.join(folder, "matches.json"))):
        batch["matches"] = [results[i] for i in sorted(results)]
        save(args.out, args.label, batch)
    failed = 0
    started = time.time()
    progress_note(args.out, args.label, state="playing", total=len(plan), played=len(plan) - len(todo), failed=0, seconds=0)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        switches = dict({} if args.draw else {"STRIKERS_BACKEND": "null", "STRIKERS_MATCH_FAST": "1"}, **extra)
        jobs = [pool.submit(play, (m, os.path.abspath(args.exe), os.path.abspath(args.data), folder, switches)) for m in todo]
        for count, future in enumerate(concurrent.futures.as_completed(jobs), 1):
            record = future.result()
            results[record["index"]] = record
            if "failed" in record:
                failed += 1
                print("  match %d (%s+%s v %s+%s) failed: %s" % (record["index"], record["team1"], record["sidekick1"],
                                                                  record["team2"], record["sidekick2"], record["failed"]), flush=True)
            progress_note(args.out, args.label, state="playing", total=len(plan), played=len(plan) - len(todo) + count, failed=failed,
                          seconds=(time.time() - started) * (len(plan) - len(todo) + count) / float(count))
            if count % 16 == 0 or count == len(jobs):
                print("  %d of %d played, %d failed, %.0f seconds so far" % (count, len(jobs), failed, time.time() - started), flush=True)
            # Each match is already durable in raw/. Double the checkpoint interval to
            # avoid rewriting the whole batch every 16 matches on a long run.
            if 16 <= count < len(jobs) and (count & (count - 1)) == 0:
                batch["matches"] = [results[i] for i in sorted(results)]
                save(args.out, args.label, batch)

    batch["matches"] = [results[i] for i in sorted(results)]
    save(args.out, args.label, batch)
    write_tables(args.out, args.label, batch)
    if not failed:
        shutil.rmtree(os.path.join(folder, "work"), ignore_errors=True)
    progress_note(args.out, args.label, state="done", total=len(plan), played=len(plan), failed=failed,
                  seconds=(time.time() - started) * len(plan) / float(max(1, len(todo))) if todo else 0)
    print()
    print(summary(args.label, batch))
    print("Kept in %s" % folder)


# ---- the board ---------------------------------------------------------------------------------

# How a play is written for the board: [hundredths of a second, kind, side, slot, x*10, y*10, ...],
# the rest depending on the kind. The page (tools/match_board/index.html) reads the same layout.
KINDS = ["has", "pass", "shot", "try", "floor", "shrug", "save", "catch", "goal", "post", "steal", "foul", "deke", "boost",
         "super", "clear"]
PASS_OUT = ["lost", "done"]
SHOT_OUT = ["goal", "saved", "post", "blocked", "off"]
TRY_OUT = ["missed", "landed", "ridden"]
HOWS = ["", "pass", "intercept", "loose"]
PLAYS_A_FILE = 124


def pack(plays):
    rows = []
    for e in plays:
        kind = e["k"]
        if kind not in KINDS:
            continue
        row = [int(round(e["t"] * 100)), KINDS.index(kind), e["s"], e["p"], int(round(e["x"] * 10)), int(round(e["y"] * 10))]
        if kind == "has":
            how = e.get("how", "")
            row += [HOWS.index(how) if how in HOWS else 0, e.get("from_s", -1), e.get("from_p", -1),
                    1 if e.get("lost") == "tackle" else 2 if e.get("lost") == "other" else 0]
        elif kind == "pass":
            row += [e.get("to_p", -1), int(round(e.get("tx", 0) * 10)), int(round(e.get("ty", 0) * 10)), e.get("lob", 0),
                    e.get("volley", 0), PASS_OUT.index(e.get("out", "lost")), e.get("perfect", 0), e.get("key", 0)]
        elif kind == "shot":
            # ty is where on the goal line the shot was aimed; chip is 1 for a lobbed shot (reported from v4 on).
            row += [int(round(e.get("chance", 0) * 1000)), int(round(e.get("chance0", 0) * 1000)), e.get("first", 0),
                    int(round(e.get("power", 0) * 100)), SHOT_OUT.index(e.get("out", "off")), int(round(e.get("ty", 0) * 10)),
                    e.get("chip", 0)]
        elif kind == "try":
            row += [1 if e.get("how") == "slide" else 0, e.get("on_s", -1), e.get("on_p", -1), e.get("ball", 0),
                    TRY_OUT.index(e.get("out", "missed")), e.get("won", 0), e.get("late", 0)]
        elif kind == "floor":
            row += [1 if e.get("how") == "slide" else 0, e.get("on_s", -1), e.get("on_p", -1), e.get("ball", 0),
                    int(round(e.get("vx", 0) * 10)), int(round(e.get("vy", 0) * 10))]
        elif kind in ("shrug", "foul"):
            row += [e.get("on_s", -1), e.get("on_p", -1)]
            if kind == "shrug":
                row.append(1 if e.get("how") == "deke" else 0)
        elif kind in ("save", "catch"):
            row += [e.get("from_s", -1), e.get("from_p", -1)]
        elif kind == "goal":
            row += [e.get("for", -1), e.get("by_s", -1), e.get("by_p", -1), e.get("assist_p", -1), e.get("worth", 1)]
        rows.append(row)
    return rows


TRACK_STEP = 2            # the board keeps the ball ten times a second and the players every TRACK_STEP-th of those


def pack_track(lines):
    """Where the ball and the ten players were through a match, from its [track] lines, packed for the page.

    Returns text (base64 of gzip), or None when the match has no such lines. What is gzipped, all
    little-endian, each list in full before the next so that like sits beside like:
      a byte 1 (this layout), a byte TRACK_STEP, two bytes n (ball samples), two bytes m (player samples);
      n times two bytes: the clock in hundredths of a second, each as the change from the one before;
      n bytes: who has the ball, side * 5 + slot, 255 for nobody;
      n times two bytes, twice: the ball's x then y in twentieths of a unit, as changes;
      n bytes: the ball's height in eighths of a unit;
      for each player, m times two bytes, twice: x then y in tenths of a unit, as changes;
      for each player, m bytes: what it was doing (see doing() in src/platform/match_report.cpp).
    The page reads it in readTrack(): change both together.
    """
    samples = []
    for line in lines:
        if not line.startswith("[track] "):
            continue
        f = dict(w.split("=", 1) for w in line.split()[1:] if "=" in w)
        try:
            b, p = f["b"], f["p"]
            place = lambda h: int(h, 16) / 40.0 - 51.2
            samples.append((int(round((float(f["t"]) + float(f.get("e", 0))) * 100)), 255 if f["o"] == "-" else int(f["o"]),
                            place(b[0:3]), place(b[3:6]), int(b[6:9], 16) / 40.0,
                            [(place(p[i * 7:i * 7 + 3]), place(p[i * 7 + 3:i * 7 + 6]), int(p[i * 7 + 6], 16)) for i in range(10)]))
        except (KeyError, ValueError, IndexError):
            continue
    if len(samples) < 2:
        return None
    samples = samples[:65535]
    slow = samples[::TRACK_STEP]
    n, m = len(samples), len(slow)

    def changes(values):
        out, last = bytearray(), 0
        for v in values:
            out += struct.pack("<h", max(-32768, min(32767, v - last)))
            last += max(-32768, min(32767, v - last))
        return out

    data = bytearray(struct.pack("<BBHH", 1, TRACK_STEP, n, m))
    data += changes([s[0] for s in samples])
    data += bytes(s[1] for s in samples)
    data += changes([int(round(s[2] * 20)) for s in samples])
    data += changes([int(round(s[3] * 20)) for s in samples])
    data += bytes(max(0, min(255, int(round(s[4] * 8)))) for s in samples)
    for i in range(10):
        data += changes([int(round(s[5][i][0] * 10)) for s in slow])
        data += changes([int(round(s[5][i][1] * 10)) for s in slow])
    for i in range(10):
        data += bytes(s[5][i][2] for s in slow)
    return base64.b64encode(gzip.compress(bytes(data), 9, mtime=0)).decode("ascii")


def script(path, call, *values):
    """A data file the page can load from a folder or a web address alike: one function call."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("%s(%s);\n" % (call, ",".join(json.dumps(v, separators=(",", ":")) for v in values)))


def board_row(m, index, week, seed, home, away):
    """Shared match layout for the balance board and private history."""
    row = [index, week, seed, home, away, m["score0"], m["score1"], m["time"], m.get("overtime", 0),
           m.get("capped", 0), m.get("attack0", 1), m.get("goal_x", 20.6), m.get("side_y", 12.1)]
    row.append([[p.get(k, 0) for k in COUNTED] for p in m["players"]])
    row.extend(m.get(k) for k in ("net_width", "net_height", "net_depth"))
    return row


def board(args):
    labels = args.labels
    if not labels:
        labels = sorted(name for name in os.listdir(args.out) if os.path.exists(os.path.join(args.out, name, "matches.json")))
    target = args.to or os.path.join(args.out, "board")
    page = os.path.join(os.path.dirname(os.path.abspath(__file__)), "match_board", "index.html")
    if not os.path.isfile(page):
        sys.exit("The board's page was not found at %s." % page)

    versions = []
    for label in labels:
        batch = load(args.out, label, must=bool(args.labels))
        if batch and batch.get("pair"):
            if args.labels:
                sys.exit("Head-to-head tests stay off the league board. Use show or compare.")
            continue
        if batch is None or batch.get("schedule") != SCHEDULE:
            if args.labels:
                sys.exit("Batch '%s' was played on an older list of matches and cannot go on the board." % label)
            continue
        folder = batch_path(args.out, label)
        done = [m for m in batch["matches"] if "failed" not in m]
        if not done:
            continue
        rows, files, tracks = [], {}, {}
        for m in done:
            home = COMBOS.index((m["team1"], m["sidekick1"]))
            away = COMBOS.index((m["team2"], m["sidekick2"]))
            rows.append(board_row(m, m["index"], m["week"], m["seed"], home, away))
            lines = read_lines(raw_path(folder, m["index"]))
            plays = derive(m, parse_plays(lines))
            files.setdefault(m["index"] // PLAYS_A_FILE, {})[m["index"]] = pack(plays)
            packed = pack_track(lines)
            if packed:
                tracks.setdefault(m["index"] // PLAYS_A_FILE, {})[m["index"]] = packed
        shutil.rmtree(os.path.join(target, "data", label), ignore_errors=True)
        script(os.path.join(target, "data", label, "matches.js"), "BOARD.matches", label, rows)
        for number_, plays in files.items():
            script(os.path.join(target, "data", label, "plays-%02d.js" % number_), "BOARD.plays", label, number_, plays)
        for number_, packed in tracks.items():
            script(os.path.join(target, "data", label, "tracks-%02d.js" % number_), "BOARD.tracks", label, number_, packed)
        first = done[0]
        versions.append({"label": label, "title": batch.get("title") or label, "note": batch.get("note", ""),
                         "created": batch.get("created", ""), "commit": batch.get("commit", ""), "dirty": bool(batch.get("dirty")),
                         "settings": batch.get("settings", ""), "rules": rules_of(done), "roles": first.get("roles", 0),
                         "perTeam": round(len(done) * 2 / len(COMBOS), 1), "matches": len(done), "failed": len(batch["matches"]) - len(done),
                         "stats": stats_of(done), "goalies": [first.get("goalie0", ""), first.get("goalie1", "")],
                         "tracked": sum(len(part) for part in tracks.values())})
        print("  %s: %d matches" % (label, len(done)), flush=True)

    if not versions:
        sys.exit("No batches to show.")
    # In the order of their labels, numbers counted as numbers: v2 before v10.
    versions.sort(key=lambda v: [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", v["label"])])
    script(os.path.join(target, "data", "index.js"), "BOARD.index",
           {"made": time.strftime("%Y-%m-%d %H:%M"), "captains": CAPTAINS, "sidekicks": SIDEKICKS, "names": NAMES,
            "statNames": STATS, "fields": COUNTED, "kinds": KINDS, "playsAFile": PLAYS_A_FILE, "cycle": CYCLE,
            "versions": versions})
    shutil.copyfile(page, os.path.join(target, "index.html"))
    print("The board is in %s (open index.html)." % target)


def main():
    parser = argparse.ArgumentParser(description="Play many computer-against-computer matches and add up what happened.")
    parser.add_argument("--exe", default=os.environ.get("STRIKERS_STATS_EXE"))
    parser.add_argument("--data", default=os.environ.get("STRIKERS_DATA"))
    parser.add_argument("--out", default=os.environ.get("STRIKERS_STATS_DIR", "match-stats"))
    commands = parser.add_subparsers(dest="command", required=True)

    r = commands.add_parser("run", help="play a batch")
    r.add_argument("label")
    size = r.add_mutually_exclusive_group()
    size.add_argument("--games", type=int, help="matches per team (default 62)")
    size.add_argument("--per-pair", type=int, help="matches per pairing, split evenly home and away (default 2)")
    r.add_argument("--pair", nargs=2, metavar=("TEAM1", "TEAM2"), help="only these teams, e.g. luigi:koopa peach:toad, with --per-pair")
    r.add_argument("--jobs", type=int, default=default_jobs(), help="matches at a time")
    r.add_argument("--set", action="append", metavar="NAME=VALUE", help="a variable for every match")
    r.add_argument("--title", help="what the board calls this version")
    r.add_argument("--note", help="a line about what changed in this version")
    r.add_argument("--fresh", action="store_true", help="replace a batch of the same label instead of continuing it")
    r.add_argument("--limit", type=int, default=0, help="play only the first so many matches, to try things out")
    display = r.add_mutually_exclusive_group()
    display.add_argument("--draw", action="store_true", help="draw the matches instead of playing them blind")
    display.add_argument("--headless", action="store_true", help="run with SDL's dummy video driver, without a desktop")

    s = commands.add_parser("show", help="print a batch's tables again")
    s.add_argument("label")

    c = commands.add_parser("compare", help="set two batches side by side")
    c.add_argument("label_a")
    c.add_argument("label_b")

    v = commands.add_parser("verify", help="check all saved match lines against a reference batch")
    v.add_argument("label")
    v.add_argument("reference", help="path to the original batch folder")

    b = commands.add_parser("board", help="write the analytics board")
    b.add_argument("labels", nargs="*")
    b.add_argument("--to", help="the folder to write it in (default: board, beside the batches)")

    p = commands.add_parser("progress", help="show how far the runs have got")
    p.add_argument("--watch", action="store_true", help="keep drawing it until every run is done")

    q = commands.add_parser("queue", help="play several batches one after another")
    q.add_argument("file", help="a JSON list of runs: label, and optionally games or per_pair, pair, limit, set, title, note, exe, jobs, headless")
    q.add_argument("--jobs", type=int, default=default_jobs())

    args = parser.parse_args()
    if args.command == "progress":
        progress(args)
    elif args.command == "queue":
        queue(args)
    elif args.command == "run":
        run(args)
    elif args.command == "show":
        print(summary(args.label, load(args.out, args.label)))
    elif args.command == "verify":
        verify(batch_path(args.out, args.label), args.reference)
    elif args.command == "compare":
        print(compare(args.label_a, load(args.out, args.label_a), args.label_b, load(args.out, args.label_b)))
    else:
        board(args)


if __name__ == "__main__":
    main()
