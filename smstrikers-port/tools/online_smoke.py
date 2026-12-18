"""Run two copies of the desktop game on one PC using the built-in online autotest."""
import argparse
import os
from pathlib import Path
import random
import re
import socket
import threading
import subprocess
import tempfile
import time


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def send(folder, command):
    with (folder / "input").open("a", encoding="ascii") as stream:
        stream.write(command + "\n")


def read(folder):
    try:
        return (folder / "log").read_text(errors="replace")
    except FileNotFoundError:
        return ""


def start(args, folder, index, port):
    folder.mkdir()
    (folder / "input").touch()
    address = "join:127.0.0.1:" if index else "host:"
    settings = dict(DATA=args.data.resolve().as_posix(), USER_DIR=folder.as_posix(),
                    CONTROL=(folder / "input").as_posix(), LOG=(folder / "log").as_posix(),
                    AUDIO=0, NO_MOVIES=1, DISCORD=0, KEYBOARD=0, NO_MESSAGEBOX=1,
                    LOG_SCENES=1, BACKEND="null", FPS_LIMIT=0, FIXED_DT=16.6833,
                    ONLINE_AUTOTEST=address + str(port), ONLINE_PUBLIC=0, ONLINE_PORT=port,
                    ONLINE_WANDER=args.seed + index, ONLINE_STATS=1,
                    ONLINE_REMATCHES=int(args.case == "rematch"))
    if args.reel:
        settings.update(LOG_NIS=1, ONLINE_TEST_REEL=1)
        # Drive both pads toward goal instead of waiting on two random walks.
        settings.pop("ONLINE_WANDER")
    if args.case == "pause":
        settings["ONLINE_WANDER_START"] = 1
    if args.relay:
        settings["RELAY_GUEST" if index else "RELAY_HOST"] = args.passes[index]
        if index:
            settings["ONLINE_AUTOTEST"] = "join:" + args.invite
    if args.record:
        # Isolated fake roster only. No companion, account or network upload.
        settings["LAB_DIR"] = folder.as_posix()
        (folder / "state.txt").write_text("rtest\nTest\nPlayer\nGuest\nGuest\nGuest\n0 0\n")
    if args.netsim:
        settings["ONLINE_NETSIM"] = args.netsim
    if args.check_roles:
        # Deliberately disagree offline. Both online copies must use all V6 rules.
        settings.update(CHARACTER_ROLES=index, ROLE_RULES=31 * index, LOG_ROLES=1)
    if args.case == folder.name + "-leaves":
        settings["ONLINE_LEAVE_AT"] = 400
    env = {k:v for k,v in os.environ.items() if not k.startswith("STRIKERS_")}
    env.update({"STRIKERS_" + k:str(v) for k,v in settings.items()})
    if args.film and not index:
        env.pop("STRIKERS_BACKEND")
        env.update(STRIKERS_WINDOW_SIZE="1280x720", STRIKERS_FULLSCREEN="0", STRIKERS_MATCH_LAB="0")
    else:
        env["SDL_VIDEODRIVER"] = "dummy"
    exe = (args.incompatible_guest if index and args.incompatible_guest else args.exe).resolve()
    with (folder / "out").open("wb") as out:
        return subprocess.Popen([str(exe)], cwd=exe.parent,
                                env=env, stdout=out, stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def verify(logs, case, exit_during=None):
    host, guest = logs
    require("host started" in host and "guest ready" in guest, "Room did not start")
    for log in logs:
        require("first tick" in log and "pads=0,1,-1,-1" in log, "Missing kickoff or slots")
        require("desync" not in log.lower(), "Possible desync. Check logs")
    if case == "pause":
        # Rollback can log predicted Start presses more than once. Only the
        # freezes that both peers released are committed pauses.
        resumes = [re.findall(r"pause resumes t=(\d+)", log) for log in logs]
        require(resumes[0] == resumes[1] and len(set(resumes[0])) == 6 and len(resumes[0]) == 6,
                "Expected three synchronized pauses per side")
        for index, log in enumerate(logs):
            freezes = {tick: slot for slot, tick in re.findall(r"slot (\d+) pauses, freeze t=(\d+)", log)}
            slots = [freezes.get(tick) for tick in resumes[index]]
            require(slots.count("0") == slots.count("1") == 3, "Missing matching freeze ticks")
            remaining, expected = [3, 3], []
            for slot in slots:
                remaining[int(slot)] -= 1
                expected.append((slot, *map(str, remaining)))
            shown = re.findall(r"pause display slot (\d+) remaining (\d+) (\d+)", log)
            require(shown == expected, f"Wrong pause counts on peer {index}: {shown} vs {expected}")
            require(f"continuing from the pause slot {index} opened (menu open 1)" in log,
                    "Local Start did not open the pause menu")
        print("PASS synchronized pause and resume ticks", resumes[0])
        for log in logs:
            after = log.rsplit("pause resumes t=", 1)[1]
            clocks = re.findall(r"clock=([\d.]+)", after)
            require(len(clocks) >= 2 and float(clocks[-1]) > float(clocks[0]),
                    "Match clock did not advance after resuming")
        return
    seeds = [re.findall(r"waiting to load, seed (\w+)", log) for log in logs]
    count = 2 if case == "rematch" else 1
    require(seeds[0] == seeds[1] and len(seeds[0]) == count, "Match seeds disagree or missing")
    if case.endswith("-leaves"):
        left = int(case == "guest-leaves")
        leaver, survivor = logs[left], logs[1-left]
        require("leaving the match at tick" in leaver and "match 0: left" in leaver,
                "Leaver did not return to the menu")
        require(f"machine {left} dropped" in survivor and "go to the CPU" in survivor,
                "No CPU handoff")
        pads = "0,-1,-1,-1" if left else "-1,1,-1,-1"
        clocks = re.findall(r"clock=([\d.]+).*pads=" + pads, survivor)
        require(len(clocks) >= 2 and float(clocks[-1]) > float(clocks[0]),
                "No evidence of continued play after handoff")
        print("PASS", case, "remaining slot", 1-left, "clock", clocks[0], "to", clocks[-1])
        return
    if count == 2:
        require(all("voted rematch" in log for log in logs), "Missing rematch votes")
    ends = [re.findall(r"last tick t=(\d+), hash (\w+)", log) for log in logs]
    require(ends[0] == ends[1] and len(ends[0]) == count, "Final ticks or hashes disagree or missing")
    if exit_during:
        # The departing client can quit before the next dump. Compare the
        # scores in the confirmed reports instead, along with every play.
        print("PASS matching final ticks and hashes", ends[0])
        return
    scores = [re.search(r"score=(\d+-\d+)", log.rsplit("last tick t=", 1)[1]) for log in logs]
    require(all(scores) and scores[0][1] == scores[1][1], "Final score missing or different")
    print("PASS", case, "final ticks and hashes", ends[0], "last score", scores[0][1])


def verify_recordings(jobs, case):
    from match_link import result
    files = [sorted((folder/"match-history").glob("*.txt")) for folder in jobs]
    expected = 0 if case.endswith("-leaves") else (2 if case == "rematch" else 1)
    require(all(len(paths) == expected for paths in files), "Missing or unexpected completed recordings")
    seen = set()
    for host, guest in zip(*files):
        lines = [p.read_text().splitlines()[1:] for p in (host, guest)]
        require(lines[0] == lines[1], "Peer recording data differs")
        require(any(" k=goal " in line for line in lines[0]), "Missing goal event")
        games = [result(p, {"rtest":{"1":"1"*64}}) for p in (host, guest)]
        first, second = (game["online"] for game in games)
        require(first["match"] not in seen and first["match"] == second["match"], "Incorrect shared ID")
        seen.add(first["match"])
        require(first["finish"] == second["finish"], "Final hashes disagree")
        require([first["slots"],second["slots"]] == [[0],[1]], "Local P1 mapped to wrong online slot")
        require(all(game["detail"][2] for game in games), "Missing replay")
    print("PASS", expected, "matched online recordings per peer")


def run(args):
    require(args.exe.is_file() and args.data.is_file(), "Check --exe and --data")
    root = Path(tempfile.mkdtemp(prefix="online-", dir=args.output)).resolve()
    print("Test logs:", root, flush=True)
    port = random.randrange(30000, 46000)
    jobs = {}
    if args.relay:
        from game_relay import Pair
        relay = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        relay.bind(("127.0.0.1", 0))
        # A bound but silent socket models a router dropping inbound packets.
        silent = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        silent.bind(("127.0.0.1", 0))
        pair = Pair(time.monotonic())
        target = {"direct": port, "fallback": silent.getsockname()[1],
                  "forced": relay.getsockname()[1]}[args.relay]
        args.invite = f"127.0.0.1:{target}"
        args.passes = pair.passes(f"127.0.0.1:{relay.getsockname()[1]}", args.invite)
        stop = threading.Event()
        worker = threading.Thread(target=pair.serve, args=(relay, stop), daemon=True)
        worker.start()
    try:
        for i, name in enumerate(("host", "guest")):
            jobs[root/name] = start(args, root/name, i, port)
            if args.film and not i:
                import match_video
                recorder = match_video.Recorder(root/name,root/name/"match-history",None)
                capture = threading.Thread(target=recorder.capture,daemon=True)
                capture.start()
            time.sleep(.4)
        deadline = time.monotonic() + args.timeout
        target = 2 if args.case == "rematch" else 1
        favorites = [set(), set()]
        receipts = [set(), set()]
        finish = None
        departing = None
        while time.monotonic() < deadline:
            logs = [read(folder) for folder in jobs]
            if args.exit_during and departing is None and all("last tick t=" in log for log in logs):
                endings = [log.rsplit("last tick t=", 1)[1] for log in logs]
                if args.exit_during == "celebration":
                    require(all("[reel] play " not in e for e in endings), "Missed celebration")
                    if all("[nis]" in e for e in endings):
                        departing = 1
                elif all("[reel] play " in e for e in endings):
                    departing = 0
                if departing is not None:
                    send(list(jobs)[departing], "quit")
                    finish = time.monotonic() + 12
            for index, ((folder, proc), log) in enumerate(zip(jobs.items(), logs)):
                if index == departing:
                    continue
                require(proc.poll() is None, folder.name + " exited early")
                if args.exit_during and "last tick t=" in log:
                    continue
                if args.reel and args.record:
                    for report in (folder / "match-history").glob("*.txt"):
                        if report.stem in receipts[index]:
                            continue
                        # Fake a first unlock, then an empty rematch receipt. Never use Firebase.
                        award = "" if receipts[index] else "1 muda 7 Page Muda\n"
                        receipt = folder / f"awards-{report.stem}.txt"
                        tmp = receipt.with_suffix(".tmp")
                        tmp.write_bytes(("confirmed\n" + award).encode("ascii"))
                        tmp.replace(receipt)
                        receipts[index].add(report.stem)
                if "enter scene 3\n" not in log:
                    send(folder, "press START" if "enter scene 2\n" in log else "press A")
                elif "first tick" in log:
                    send(folder, "dump")
                    if args.reel and log.rfind("first tick") > log.rfind("last tick t="):
                        send(folder, "stick -100 0 360" if index else "stick 100 0 360")
                        send(folder, "press B 35")
                if args.reel and "last tick t=" in log:
                    ending = log.rsplit("last tick t=", 1)[1]
                    if "[reel] play " in ending and "reel finished, opening vote" not in ending:
                        # Let the host finish first. Its Start must leave the guest browsing.
                        if index and logs[0].count("reel finished, opening vote") < log.count("last tick t="):
                            continue
                        if "[reel] manual 1 " not in ending:
                            button = "A"
                        elif "[reel] manual -1 " not in ending:
                            button = "B"
                        elif args.record and len(favorites[index]) < log.count("last tick t="):
                            request = folder / "favorite.txt"
                            if request.exists():
                                ticket, mid, pad, moment, kind = request.read_text("ascii").split()
                                require(pad == "1" and kind in ("6", "8") and int(moment) >= 0
                                        and mid not in favorites[index]
                                        and mid in {p.stem for p in (folder / "match-history").glob("*.txt")},
                                        "Wrong controller, moment or match for favorite")
                                favorites[index].add(mid)
                                request.unlink()
                                # Stand in for the companion. No cloud calls or real controller keys.
                                (folder / "favorite-result.txt").write_text(f"{ticket} saved\n", "ascii")
                                continue
                            button = "Y"
                        else:
                            button = "START"
                        send(folder, "press " + button)
            if args.incompatible_guest:
                require(all("first tick" not in log for log in logs), "Incompatible match started")
                if "That room speaks online protocol" in logs[1]:
                    break
            elif args.case == "pause" and not args.record:
                # This checks the pause protocol. Avoid waiting for sudden death.
                if all(log.count("pause resumes t=") >= 6 for log in logs):
                    finish = finish or time.monotonic() + 5
            elif args.case.endswith("-leaves"):
                if args.finish_handoff:
                    survivor = logs[int(args.case == "host-leaves")]
                    if "last tick t=" in survivor:
                        finish = finish or time.monotonic() + 1
                elif any("leaving the match" in log for log in logs):
                    finish = finish or time.monotonic() + 7
            elif all(log.count("last tick t=") >= target for log in logs):
                if not args.reel or all(log.count("reel finished, opening vote") == target for log in logs):
                    finish = finish or time.monotonic() + 1
            if finish and time.monotonic() >= finish:
                break
            time.sleep(.1 if args.exit_during and any("last tick t=" in log for log in logs) else .6)
        else:
            raise RuntimeError("Test timed out. Check the logs for overtime or stalled play")
    finally:
        if args.relay:
            stop.set()
            worker.join()
            relay.close()
            silent.close()
        for folder, proc in jobs.items():
            if proc.poll() is None:
                send(folder, "quit")
        for proc in jobs.values():
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=6)
    require(all(p.returncode == 0 for p in jobs.values()), "Game did not exit cleanly")
    if args.incompatible_guest:
        print("PASS incompatible guest rejected before kickoff")
        return
    verify([read(folder) for folder in jobs], args.case, args.exit_during)
    if args.exit_during:
        require(departing is not None, "Post-match exit did not run")
        verify_recordings(jobs, args.case)
        print("PASS both confirmed reports survived", ("host","guest")[departing], "exit during", args.exit_during)
        return
    if args.reel:
        for folder in jobs:
            for ending in read(folder).split("last tick t=")[1:]:
                require(re.search(r"fn='(GoalSuddenDeath|ImplGameEnd|GameEndNoSuddenDeath)'", ending)
                        and "[reel] play " in ending and "[reel] manual 1 " in ending
                        and "[reel] manual -1 " in ending and "reel finished, opening vote" in ending,
                        "Missing celebration, clip controls or local finish")
        print("PASS independent celebrations, highlight navigation and Start on both peers")
        if args.record:
            for folder in jobs:
                seen = re.findall(r"\[lab\] full-time badges (\d+)", read(folder))
                require(seen == ["1", "0"][:target], "Wrong full-time summary: " + str(seen))
            print("PASS isolated badge receipts on both peers")
            require(all(len(saved) == target for saved in favorites), "Missing favorite requests")
            print("PASS favorite requests for each local controller and finished match")
    if args.relay:
        require((pair.forwarded > 0) == (args.relay != "direct"), "Unexpected transport")
        print("PASS", args.relay, pair.forwarded, "relayed game packets")
    if args.record:
        verify_recordings(jobs, args.case)
        if args.finish_handoff:
            require(all("full-time badges" not in read(folder) for folder in jobs),
                    "Unexpected award after a CPU handoff")
            print("PASS survivor finished with CPU and no linked result")
    if args.film:
        recorder.stop.set()
        capture.join(10)
        (root/"host"/"film.bin").unlink(missing_ok=True)
        from match_history import read_game
        import json
        require(len(recorder.buffers)==target, "Missing rendered film")
        for mid, film in recorder.buffers.items():
            times = film.times
            require(times[-1]-times[0]>1000,"Short film")
            _,plays,_ = read_game(root/"host"/"match-history"/(mid+".txt"))
            cuts = [dict(start=p[0]-800,end=p[0]+150) for p in plays if p[1] in (6,8)]
            film.keep(cuts)
            require(film.groups,"No goal or save captured")
            # Disposable Windows playback fixtures. Never export a whole game.
            folder = root/"host"/("scenes-"+mid)
            folder.mkdir()
            (folder/"header").write_bytes(film.header)
            (folder/"clock.json").write_text(json.dumps(times))
            for i,part in film.groups.items():
                (folder/str(i)).write_bytes(part)
            print("PASS rendered game",len(times),"frames",len(film.groups),"selected groups")
    if args.check_roles:
        applied = []
        for folder in jobs:
            # Rollbacks can repeat a kickoff on only one peer. Compare distinct values.
            applied.append(set(re.findall(r"\[roles\] (?:role|kick-off) .*", read(folder))))
        require(applied[0] and applied[0] == applied[1], "Role or kickoff stats missing or unequal")
        for kind in ("role", "kick-off"):
            require(any(line.startswith(f"[roles] {kind} ") for line in applied[0]), f"Missing {kind} stats")
        print("PASS matching online stats despite opposite offline settings")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--exe", type=Path, default=os.getenv("STRIKERS_EXE", "build/strikers.exe"))
    cli.add_argument("--data", type=Path, default=os.getenv("STRIKERS_DATA", "game.iso"))
    cli.add_argument("--output", type=Path, help="Existing parent for temporary test folders")
    cli.add_argument("--case", choices=("match","rematch","pause","guest-leaves","host-leaves"), default="rematch")
    cli.add_argument("--record", action="store_true", help="Create local test recordings with a disposable roster")
    cli.add_argument("--reel", action="store_true", help="Exercise both local highlight reels before voting")
    cli.add_argument("--relay", choices=("direct", "fallback", "forced"), help="Test a paired loopback relay")
    cli.add_argument("--netsim", help="One-way delay in ms,jitter in ms,loss percent (e.g. 15,3,0.5)")
    cli.add_argument("--timeout", type=int, default=420)
    checks = cli.add_mutually_exclusive_group()
    checks.add_argument("--check-roles", action="store_true", help="Compare online stats with conflicting offline overrides")
    checks.add_argument("--incompatible-guest", type=Path, help="Older game executable expected to get a protocol error")
    cli.add_argument("--seed", type=int, default=514, help="Controller input seed, not the match seed")
    cli.add_argument("--film", action="store_true", help="Render the local host and encode temporary game video")
    cli.add_argument("--exit-during", choices=("celebration","highlights"),
                     help="Quit one client after confirmation and verify both recordings")
    cli.add_argument("--finish-handoff", action="store_true",
                     help="Finish the match with a CPU substitute and verify no linked result")
    args = cli.parse_args()
    if args.finish_handoff and (not args.case.endswith("-leaves") or not args.record or args.incompatible_guest):
        cli.error("--finish-handoff requires --record with a host-leaves or guest-leaves case")
    if args.exit_during and (args.case != "match" or not args.reel or not args.record or args.film):
        cli.error("--exit-during requires --case match --reel --record without --film")
    if args.film and not (args.record and args.reel):
        cli.error("--film requires --record --reel")
    if args.reel and (args.case not in ("match", "rematch") or args.incompatible_guest):
        cli.error("--reel requires a compatible match or rematch")
    run(args)
