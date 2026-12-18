"""Sync completed linked local and online matches and their participant-only recordings."""
import argparse
from contextlib import closing, contextmanager
import ctypes
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import http.client
import json
import os
import re
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from urllib import request, error
import webbrowser

from match_history import history_folder, read_game
from match_video import Recorder

SITE = "https://strikers-match-lab.firebaseapp.com/"
ENDPOINT = "https://us-central1-strikers-match-lab.cloudfunctions.net/controller_link"


class Rejected(RuntimeError):
    """Permanent refusal. Never retry a different identity on the same result."""


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


@lru_cache(maxsize=1)
def mac_https():
    import ssl
    # A frozen Python cannot rely on a local Python installation's CA path.
    context = ssl.create_default_context(cafile=str(Path(__file__).with_name("roots.crt"))
                                         if getattr(sys, "frozen", False) else None)
    return request.HTTPSHandler(context=context)


def call(action, **fields):
    data = json.dumps({"data": dict(fields, action=action)}).encode()
    req = request.Request(ENDPOINT, data, {"Content-Type": "application/json"})
    try:
        handlers = [NoRedirect]
        if sys.platform == "darwin":
            handlers.append(mac_https())
        with request.build_opener(*handlers).open(req, timeout=45 if action=="film" else 7) as r:
            reply = json.load(r)
            if not isinstance(reply, dict) or not isinstance(reply.get("result"), dict):
                raise OSError("Missing Match Lab response")
            return reply["result"]
    except (http.client.HTTPException, ValueError) as ex:
        raise OSError("Incomplete Match Lab response") from ex
    except error.HTTPError as ex:
        # A gateway error (including an HTML 403) must not discard an offline game.
        with ex:
            try:
                status = json.load(ex)["error"]["status"]
            except (ValueError, TypeError, KeyError, http.client.HTTPException):
                status = None
        if ex.code in (400, 401, 403, 409) and status in (
                "INVALID_ARGUMENT", "UNAUTHENTICATED", "PERMISSION_DENIED", "ALREADY_EXISTS"):
            raise Rejected(status) from None
        raise


if sys.platform == "win32":
    # Importing wintypes itself raises ValueError on older Mac Pythons.
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("ptr", ctypes.c_void_p)]


@lru_cache(maxsize=1)
def mac_key():
    # Use the login Keychain for a small random key. Queued replays can be large.
    sec = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    service, account = b"Strikers Match Lab", b"controllers-v1"
    void, number = ctypes.c_void_p, ctypes.c_uint32
    fields = [void, number, ctypes.c_char_p, number, ctypes.c_char_p]
    sec.SecKeychainFindGenericPassword.argtypes = fields + [ctypes.POINTER(number), ctypes.POINTER(void), void]
    sec.SecKeychainAddGenericPassword.argtypes = fields + [number, void, void]
    sec.SecKeychainItemFreeContent.argtypes = [void, void]
    args = (None, len(service), service, len(account), account)
    size, ptr = ctypes.c_uint32(), ctypes.c_void_p()
    status = sec.SecKeychainFindGenericPassword(*args, ctypes.byref(size), ctypes.byref(ptr), None)
    if status == -25300:  # errSecItemNotFound
        key = secrets.token_bytes(32)
        status = sec.SecKeychainAddGenericPassword(*args, len(key), key, None)
        if not status:
            return key
    if status:
        raise OSError(f"Match Lab Keychain access failed ({status})")
    try:
        if size.value != 32:
            raise ValueError("Invalid Match Lab key")
        return ctypes.string_at(ptr, size.value)
    finally:
        sec.SecKeychainItemFreeContent(None, ptr)


def protect(data, decrypt=False):
    if sys.platform == "darwin":
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        cipher = AESGCM(mac_key())
        label = b"Strikers Match Lab controllers v1"
        if decrypt:
            return cipher.decrypt(data[:12], data[12:], label)
        nonce = secrets.token_bytes(12)
        return nonce + cipher.encrypt(nonce, data, label)
    # Windows DPAPI binds saved grants to this user's Windows login.
    buf = ctypes.create_string_buffer(data)
    src, dest = Blob(len(data), ctypes.addressof(buf)), Blob()
    api = ctypes.windll.crypt32
    func = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not func(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dest)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(dest.ptr, dest.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.ptr))


def remove_if_present(path):
    # The compatibility launcher also supports Python 3.7 on Intel Macs.
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def write(path, contents):
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(contents)
    for attempt in range(6):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(.015)


@dataclass
class PendingClip:
    owner: str
    payload: object  # encrypted Path for remembered controllers, otherwise in-memory movie
    expires: int
    due: float = 0
    attempts: int = 0


class ClipOutbox:
    """Only finished, server-selected edits. Never store the capture buffer or a grant."""
    MAX_CLIPS = 24
    LIFETIME = 24 * 3600

    def __init__(self, folder, players, session_only):
        self.folder = folder / "pending-clips"
        self.session_only = session_only
        self.paused = os.getenv("STRIKERS_MATCH_VIDEO") == "0"
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.entries = {}
        self.warning = ""
        self.update(players)
        if session_only or not self.folder.is_dir():
            return
        for path in self.folder.glob("*.tmp"):
            if re.fullmatch("[a-f0-9]{64}", path.stem):
                try:
                    path.unlink()
                except OSError:
                    self.warning = "Could not clean up an incomplete clip."
        for path in sorted(self.folder.glob("*.bin")):
            if not re.fullmatch("[a-f0-9]{64}", path.stem):
                continue
            try:
                owner, _, expires = self.read(path)
                if (owner not in self.players or not self.players[owner]["remember"]
                        or expires <= time.time() or len(self.entries) >= self.MAX_CLIPS):
                    path.unlink()
                    continue
                self.entries[path.stem] = PendingClip(owner, path, expires)
            except OSError:
                self.warning = "Clip storage unavailable. Restart to retry."
            except (ValueError, TypeError, KeyError):
                self.warning = "Could not recover a clip. Match results are safe."
                try:
                    remove_if_present(path)
                except OSError:
                    pass

    @staticmethod
    def owner(key):
        return hashlib.sha256(key.encode("ascii")).hexdigest()

    def update(self, players):
        with self.lock:
            self.players = {self.owner(p["key"]):p for p in players.values()}
            for token, entry in list(self.entries.items()):
                if entry.owner not in self.players or entry.expires <= time.time():
                    self.remove(token)

    def remove(self, token):
        payload = self.entries.pop(token).payload
        if isinstance(payload, Path):
            try:
                remove_if_present(payload)
            except OSError:
                self.warning = "Could not clear a local clip. Restart to retry."

    def read(self, path):
        if path.stat().st_size > 9_000_000:
            raise ValueError("Oversized clip")
        try:
            owner, movie, expires = json.loads(protect(path.read_bytes(), True))
        except OSError:
            raise
        except Exception as error:
            raise ValueError("Unreadable clip") from error
        if not (isinstance(movie, dict) and set(movie)=={"id","clip","video","markers","partial"}
                and isinstance(expires, int) and isinstance(owner, str)
                and self.token(owner, movie)==path.stem):
            raise ValueError("Invalid clip")
        return owner, movie, expires

    @staticmethod
    def token(owner, movie):
        return hashlib.sha256(f'{owner}/{movie["id"]}/{movie["clip"]}'.encode()).hexdigest()

    def enqueue(self, action, *, key, **movie):
        # Called by the editor thread. A slow network must never hold up the next edit.
        owner = self.owner(key)
        token = self.token(owner, movie)
        with self.lock:
            player = self.players.get(owner)
            if self.paused or action != "film" or not player or token in self.entries:
                return
            if len(self.entries) >= self.MAX_CLIPS:
                self.warning = "Clip queue full. Match results are safe."
                return
            durable = player["remember"] and not self.session_only
            expires = int(min(time.time()+self.LIFETIME, player["expires"]))
        payload = movie
        if durable:
            try:
                sealed = protect(json.dumps([owner,movie,expires]).encode())
                self.folder.mkdir(mode=0o700, exist_ok=True)
                payload = self.folder / (token+".bin")
                write(payload, sealed)
            except Exception:
                # No plaintext fallback on disk. Still try this session.
                payload = movie
                self.warning = "Clip storage unavailable. Keep the game open."
        with self.lock:
            self.entries[token] = PendingClip(owner, payload, expires)
            if owner not in self.players:
                self.remove(token)

    def deliver(self):
        with self.lock:
            for token, entry in self.entries.items():
                if entry.expires <= time.time() or (not self.paused and entry.due <= time.monotonic()):
                    break
            else:
                return False
            if entry.expires <= time.time():
                self.remove(token)
                return True
        try:
            payload = entry.payload
            movie = self.read(payload)[1] if isinstance(payload, Path) else payload
            with self.lock:
                if self.entries.get(token) is not entry:
                    return True
                key = self.players[entry.owner]["key"]
            if not call("film", key=key, **movie).get("complete"):
                raise OSError("Missing upload confirmation")
        except Rejected:
            self.warning = "Clip declined. Match results are safe."
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
            with self.lock:
                if self.entries.get(token) is entry:
                    entry.due = time.monotonic()+min(300, 5 * 2**min(entry.attempts,6))
                    entry.attempts += 1
            return True
        with self.lock:
            if self.entries.get(token) is entry:
                self.remove(token)
        return True

    def run(self):
        while not self.stop.is_set():
            if not self.deliver():
                self.stop.wait(.5)

    def status(self):
        with self.lock:
            n = len(self.entries)
            if n:
                if self.paused:
                    return "Clip uploads paused. Recording is disabled."
                suffix = " Keep game open." if any(isinstance(e.payload,dict) for e in self.entries.values()) else ""
                return f"{n} clip{'s' if n!=1 else ''} waiting to sync."+suffix
            return self.warning


def make_url(key, pad, issued):
    link_id = hashlib.sha256(key.encode("ascii")).hexdigest()
    return f"{SITE}#pair={link_id}&pad={pad}&at={issued}"


def matrix(url):
    try:
        import qrcode
    except ImportError:
        return 0, ""
    image = qrcode.QRCode(border=4)
    image.add_data(url)
    grid = image.get_matrix()
    return len(grid), "".join("1" if cell else "0" for row in grid for cell in row)


def result(path, snapshots):
    with path.open(encoding="utf8") as stream:
        header = stream.readline(1024).split()
    roster = next((x[4:] for x in header if x.startswith("lab=")), "")
    if roster not in snapshots:
        return None
    row, plays, track = read_game(path)
    meta = row[-1]
    pads = [dict(pad=i, side=side, key=snapshots[roster][str(i)])
            for i, side in enumerate(meta["pads"], 1)
            if side in (0, 1) and str(i) in snapshots[roster]]
    if not pads or meta["id"] != path.stem:
        return None
    game = dict(id=meta["id"], started=meta["started"], homeTeam=row[3], awayTeam=row[4],
                homeGoals=row[5], awayGoals=row[6], pads=pads)
    game["build"] = meta["build"]
    if meta["mode"] == "online":
        fields = dict(w.split("=", 1) for w in header if "=" in w)
        with path.open(encoding="utf8") as stream:
            end = next(line.strip() for line in stream if line.startswith("[confirmed] "))
        # Stable across both machines, different for a rematch. No peer identifiers.
        game["online"] = dict(
            match=hashlib.sha256(fields["session"].encode()).hexdigest(),
            finish=hashlib.sha256(end.encode()).hexdigest(),
            slots=[int(fields["slot%d" % (p["pad"] - 1)]) for p in pads])
    public = {k:meta[k] for k in ("started","rules","roles","goalies","build")}
    game["detail"] = [row[:-1] + [public], plays, track]
    return game


def badge_receipt(game, response):
    """Only this upload's local controller numbers and display text enter the game."""
    if not response.get("saved"):
        return b"local\n"
    awards = response.get("awards")
    if not isinstance(awards, list) or len(awards) > 320:
        return b"saved\n"  # Older server or a deferred badge refresh.
    pads = {p["pad"] for p in game["pads"]}
    lines = ["confirmed"]
    for item in awards:
        if not isinstance(item, dict):
            return b"saved\n"
        pad, key, title = (item.get(field) for field in ("pad", "key", "title"))
        if (type(pad) is not int or pad not in pads or not isinstance(key, str)
                or not re.fullmatch("[a-z]{1,24}", key)
                or not isinstance(title, str) or not re.fullmatch("[ -~]{1,72}", title)):
            return b"saved\n"
        lines.append(f"{pad} {key} {title}")
    return ("\n".join(lines) + "\n").encode("ascii")


class Companion:
    def __init__(self, folder, ipc, *, session_only=False):
        self.folder, self.ipc = folder, ipc
        self.recorder = None
        self.vault = folder / "controllers.bin"
        # Portable installs without encrypted storage keep grants in memory only.
        self.session_only = session_only or sys.platform.startswith("linux")
        data = json.loads(protect(self.vault.read_bytes(), True)) if not self.session_only and self.vault.exists() else {}
        self.players = {i: p for i, p in data.get("players", {}).items()
                        if p["remember"] and p["expires"] > time.time()}
        self.clips = ClipOutbox(folder, self.players, self.session_only)
        self.queue = data.get("queue", {})
        self.snapshots = data.get("snapshots", {})
        self.seen = set()
        self.room = None
        self.online_key = None
        self.presence_state = None
        self.presence_due = 0
        self.presence_roster = None
        self.pending = None
        self.retry = self.poll = self.check = 0
        self.note = "Offline guest games stay on this device."
        self.roster = "off"
        # Recover completed files if the previous game or launcher was interrupted.
        self.scan()
        self.snapshots = {}
        self.publish(True)

    def save(self):
        if self.session_only:
            return
        data = dict(players=self.players, queue=self.queue, snapshots=self.snapshots)
        if sys.platform == "darwin" and not any(data.values()):
            remove_if_present(self.vault)
            return
        write(self.vault, protect(json.dumps(data).encode()))

    def publish(self, changed=False):
        if changed:
            self.clips.update(self.players)
            self.roster = "r" + secrets.token_hex(12) if self.players else "off"
            if self.players:
                self.snapshots[self.roster] = {i: p["key"] for i, p in self.players.items()}
            self.save()
        names = [self.players.get(str(i), {}).get("alias", "Guest") for i in range(1, 5)]
        pending, width, bits = 0, 0, ""
        self.clip_status = self.clips.status()
        note = self.clip_status or self.note
        if self.pending:
            pending = self.pending["pad"]
            width, bits = self.pending["qr"]
            note = f"P{pending}  Scan or press F10. Valid for 5 min." if width else "Press F10 to continue in your browser."
        elif self.queue:
            note = f"{len(self.queue)} match(es) waiting to sync."
        state = "\n".join([self.roster, note, *names, f"{pending} {width}", bits, ""])
        write(self.ipc / "state.txt", state.encode("ascii"))

    def commands(self):
        path = self.ipc / "command.txt"
        if not path.exists():
            return
        try:
            line = path.read_text(encoding="ascii")
            if not line.endswith("\n"):
                return
            path.unlink()
        except PermissionError:
            return
        pad, action = line.strip().split()
        if pad not in ("1", "2", "3", "4"):
            return
        if action == "forget" and pad in self.players:
            p = self.players.pop(pad)
            self.note = f"P{pad} signed out."
            # A late file from a signed-out roster must not be submitted on restart.
            self.snapshots = {k: slots for k, slots in self.snapshots.items()
                              if p["key"] not in slots.values()}
            self.queue = {k: g for k, g in self.queue.items()
                          if all(slot["key"] != p["key"] for slot in g["pads"])}
            self.publish(True)
            try:
                call("forget", key=p["key"])
            except (OSError, Rejected):
                self.note = "Signed out locally. Check linked devices online."
                self.publish()
            return
        if action == "cancel":
            self.pending = None
            self.note = "Link request cancelled."
        elif action in ("pair", "browser") and pad not in self.players:
            if not self.pending or self.pending["pad"] != pad:
                key, issued = secrets.token_hex(32), int(time.time())
                url = make_url(key, pad, issued)
                self.pending = dict(pad=pad, key=key, issued=issued, url=url, qr=matrix(url))
                self.poll = time.monotonic() + 3
            if action == "browser":
                if sys.platform == "darwin":
                    subprocess.run(["/usr/bin/open", self.pending["url"]], timeout=10)
                else:
                    webbrowser.open(self.pending["url"])
        self.publish()

    def status(self, pad, key):
        try:
            data = call("status", key=key)
        except Rejected:
            data = {"pending": True}
        if data.get("pending") or data.get("pad") != int(pad):
            if pad in self.players:
                del self.players[pad]
                self.note = f"P{pad} disconnected."
                self.publish(True)
            return
        if pad not in self.players:
            self.players[pad] = dict(data, key=key)
            self.pending = None
            self.note = f"P{pad} linked. Stats and replays sync automatically."
            self.publish(True)

    def scan(self):
        for path in self.folder.glob("*.txt"):
            if path.name in self.seen:
                continue
            if self.snapshots:
                try:
                    game = result(path, self.snapshots)
                except (ValueError, TypeError, KeyError, IndexError, OverflowError):
                    game = None
                except OSError:
                    continue
                if game:
                    self.queue[game["id"]] = game
                    self.save()
            self.seen.add(path.name)

    def flush(self):
        for match_id, game in list(self.queue.items()):
            try:
                video = self.recorder and "detail" in game and self.recorder.available(match_id)
                response = call("submit", game=game, **({"cinema":2} if video else {}))
                if not response.get("saved"):
                    return
                self.note = "Match saved to Match Lab."
                if video and isinstance(response.get("clips"),list):
                    source = "online:"+game["online"]["match"] if "online" in game else "grudge:"+match_id
                    ref = hashlib.sha256(source.encode("ascii")).hexdigest()
                    keys = {p["pad"]:p["key"] for p in game["pads"]}
                    jobs = [(keys[j["pad"]],j) for j in response["clips"] if j.get("pad") in keys]
                    saves = [dict(start=e[0]-800,end=e[0]+150) for e in game["detail"][1] if e[1] in (6,8)]
                    self.recorder.pending.put((match_id,ref,jobs,saves))
            except Rejected as ex:
                if ex.args == ("INVALID_ARGUMENT",) and "detail" in game:
                    # Oversized or unsupported recording. Preserve the result.
                    del game["detail"]
                    self.save()
                    continue
                self.note = ("Conflicting match result. Saved locally only." if ex.args == ("ALREADY_EXISTS",)
                             else "Local only. Check links and use one account per pad.")
                response = {}
            if re.fullmatch(r"[0-9]{9,11}-[0-9]{1,22}", match_id):
                try:
                    write(self.ipc / f"awards-{match_id}.txt", badge_receipt(game, response))
                except OSError:
                    pass  # A missing display must never resubmit a completed game.
            del self.queue[match_id]
            self.save()
            self.publish()
            print(self.note, flush=True)

    def favorite(self):
        path = self.ipc / "favorite.txt"
        if not path.exists():
            return
        status = "failed"
        ticket = "0"
        try:
            ticket, mid, pad, timecode, kind = path.read_text("ascii").split()
            if not re.fullmatch(r"[0-9]{9,11}-[0-9]{1,22}", mid) or kind not in ("6","8"):
                raise ValueError
            # Only a linked player who was on the pitch at kickoff can save this reel.
            recording = self.folder / (mid + ".txt")
            if not recording.exists() or mid in self.queue:
                if time.time() - path.stat().st_mtime < 8:
                    return  # wait for the final report and normal upload
                raise ValueError
            game = result(recording, self.snapshots)
            key = self.players.get(pad, {}).get("key")
            if not game or not key or not any(p["pad"]==int(pad) and p["key"]==key for p in game["pads"]):
                status = "guest"
            else:
                events = game["detail"][1]
                # Reel locks can lag the goal/save. Use the actual event clock in Match Lab.
                times = [e[0] for e in events if e[1]==int(kind) and abs(e[0]-int(timecode))<=200]
                if times:
                    t = min(times, key=lambda x:abs(x-int(timecode)))
                    source = "online:"+game["online"]["match"] if "online" in game else "grudge:"+mid
                    ref = hashlib.sha256(source.encode("ascii")).hexdigest()
                    video = self.recorder and self.recorder.available(mid)
                    response = call("favorite", key=key, id=ref, t=t, **({"cinema":2} if video else {}))
                    if response.get("saved"):
                        status = "saved"
                        if video and response.get("job"):
                            self.recorder.pending.put((mid,ref,[(key,response["job"])],None))
        except (Rejected, ValueError, OSError, KeyError, IndexError, TypeError):
            pass
        remove_if_present(path)
        write(self.ipc / "favorite-result.txt", f"{ticket} {status}\n".encode("ascii"))

    def room_status(self, status):
        write(self.ipc / "invite.txt", (self.room["ticket"] + " " + status + "\n").encode("ascii"))

    def close_room(self):
        room, self.room = self.room, None
        if room and room.get("host") and room.get("code"):
            try:
                call("room", key=room["key"], op="close", code=room["code"])
            except (Rejected, OSError, KeyError, ValueError):
                pass  # Expiry is enforced independently by the directory.

    def presence(self):
        # Only advertise while the game actively renews its Online Play session.
        try:
            path = self.ipc / "activity.txt"
            state = path.read_text("ascii").strip() if abs(time.time()-path.stat().st_mtime) < 12 else ""
        except OSError:
            state = ""
        player = self.players[min(self.players)] if self.players else None
        key = player["key"] if player and state in ("ready", "lobby", "playing") else None
        output = self.ipc / "directory.txt"
        if self.online_key != key:
            old, self.online_key = self.online_key, key
            self.presence_due = 0
            remove_if_present(output)
            if old:
                try:
                    call("room", key=old, op="leave")
                except (Rejected, OSError, ValueError, KeyError):
                    pass  # The presence lease expires on its own.
        if not key:
            return
        now = time.monotonic()
        if self.presence_state == state and self.presence_roster == self.roster and now < self.presence_due:
            return
        self.presence_roster = self.roster
        self.presence_state = state
        self.presence_due = now + (15 if state != "ready" else 8)
        try:
            result = call("room", key=key, op="presence", state=state)
            lines = [f"{self.roster} {int(time.time())} {result['alias']}"]
            invite = result.get("invite")
            if invite:
                lines.append(f"invite {invite['code']} {invite['alias']}")
            for row in sorted(result["players"], key=lambda p: p["alias"].lower()):
                lines.append(f"{row['state']} {row['id']} {row['alias']}")
            write(output, ("\n".join(lines)+"\n").encode("ascii"))
        except Rejected as error:
            remove_if_present(output)
            if error.args == ("PERMISSION_DENIED",):
                self.players = {i:p for i,p in self.players.items() if p["key"] != key}
                self.note = "Access expired. Link a controller again."
                self.publish(True)
        except (OSError, KeyError, ValueError):
            pass  # The game rejects stale directory files.

    def rooms(self):
        now = time.monotonic()
        command = self.ipc / "room.txt"
        try:
            parts = command.read_text("ascii").split()
            command.unlink()
        except (FileNotFoundError, PermissionError):
            parts = []
        if len(parts) >= 2:
            ticket, op, *values = parts
            if op == "decline" and len(values) == 1:
                if self.online_key:
                    self.presence_due = 0
                    try:
                        call("room", key=self.online_key, op="decline", code=values[0])
                    except (OSError, Rejected):
                        pass
                return
            if op in ("invite", "request", "approve") and len(values) != (2 if op == "request" else 1):
                return
            if op in ("create", "request", "invite"):
                self.close_room()
                player = self.players[min(self.players)] if self.players else None
                self.room = dict(ticket=ticket, host=op in ("create", "invite"), key=player and player["key"],
                                 poll=now+4, until=now+300)
            if not self.room or self.room["ticket"] != ticket:
                return
            if op == "close":
                self.close_room()
                return
        elif self.room and self.room["poll"] <= now:
            op = "poll"
        else:
            return
        r = self.room
        if now >= r["until"] or not any(p["key"] == r["key"] for p in self.players.values()):
            self.room_status("error Code expired or controller not linked. Sign in with F8.")
            self.close_room()
            return
        r["poll"] = now+4
        args = dict(key=r["key"], op=op)
        if op == "request":
            r["code"], r["public"] = values
        if op == "invite":
            args["target"] = values[0]
        if op not in ("create", "invite"):
            args["code"] = r["code"]
        if "public" in r:
            args["public"] = r["public"]
        if op == "approve":
            args["address"] = values[0]
        try:
            result = call("room", **args)
            if op in ("create", "invite"):
                r["code"] = result["code"]
                self.room_status(("sent " if op == "invite" else "code ")+r["code"])
            elif op == "approve":
                self.room_status("approved")
                r["poll"] = r["until"] = now+30
            elif op == "poll" and r["host"] and result.get("public"):
                r["public"] = result["public"]
                self.room_status("ask "+r["public"]+" "+result["alias"])
            elif op == "poll" and not r["host"] and result.get("address"):
                self.room_status("join "+result["address"])
                self.room = None
            r["misses"] = 0
        except Rejected:
            self.room_status("error Invite declined or no longer available." if r.get("host") else "error Room unavailable. Check the code and try again.")
            self.close_room()
        except (OSError, KeyError, ValueError):
            # A poll only reads the existing room. Keep the original deadline
            # and ticket, and never repeat an invite, request or approval.
            if op == "poll" and r.get("misses", 0) < 2:
                r["misses"] = r.get("misses", 0)+1
                r["poll"] = time.monotonic()+4
                return
            self.room_status("error Could not confirm with Match Lab. Check your connection and try again.")
            self.close_room()

    def tick(self):
        self.commands()
        if self.clip_status != self.clips.status():
            self.publish()
        self.rooms()
        self.presence()
        now = time.monotonic()
        for pad, p in list(self.players.items()):
            if p["expires"] <= time.time():
                del self.players[pad]
                self.note = f"P{pad} expired. Please link again."
                self.publish(True)
        if self.pending and time.time() > self.pending["issued"] + 300:
            self.pending = None
            self.note = "Request expired. Press F9 for a new code."
            self.publish()
        if self.pending and now >= self.poll:
            self.poll = now + 4
            self.status(self.pending["pad"], self.pending["key"])
        if now >= self.retry:
            self.retry = now + 15
            self.flush()
        self.favorite()
        if now >= self.check:
            self.check = now + 300
            for pad, p in list(self.players.items()):
                self.status(pad, p["key"])

    def run(self, exe):
        child = subprocess.Popen([str(exe)], cwd=exe.parent,
                                 env=dict(os.environ, STRIKERS_LAB_DIR=str(self.ipc)))
        self.monitor(lambda: child.poll() is None)
        return child.returncode

    def monitor(self, running):
        worker = threading.Thread(target=self.clips.run, daemon=True)
        worker.start()
        try:
            with Recorder(self.ipc, self.folder, self.clips.enqueue) as recorder:
                self.recorder = recorder if recorder.exe else None
                self.monitor_game(running)
        finally:
            self.clips.stop.set()
            worker.join(timeout=2)

    def monitor_game(self, running):
        scan_at = 0
        while running():
            if time.monotonic() >= scan_at:
                before = len(self.queue)
                self.scan()
                if len(self.queue) != before:
                    self.retry = 0
                    self.publish()
                scan_at = time.monotonic() + 1
            try:
                self.tick()
            except (OSError, ValueError, KeyError):
                self.note = "Offline. Keep the game open to retry." if self.session_only else "Offline. Linked games retry automatically."
                self.publish()
            time.sleep(.25)
        self.close_room()
        remove_if_present(self.ipc / "activity.txt")
        self.presence()
        self.scan()
        try:
            self.flush()
        except (OSError, ValueError, KeyError):
            print("Results queued. Open the linked launcher again to retry.")
        self.snapshots = {}
        self.players = {i: p for i, p in self.players.items() if p["remember"]}
        self.save()



@contextmanager
def watch_game(pid):
    if sys.platform.startswith("linux"):
        # SDL launches the helper as a direct child. Reparenting ends the session.
        yield lambda: os.getppid() == pid
        return
    if sys.platform == "darwin":
        import select
        with closing(select.kqueue()) as queue:
            event = select.kevent(pid, filter=select.KQ_FILTER_PROC,
                                 flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                 fflags=select.KQ_NOTE_EXIT)
            queue.control([event], 0, 0)
            yield lambda: not queue.control(None, 1, 0)
        return
    # Wait on the exact game process. A later process reusing its ID cannot inherit this link.
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        raise ctypes.WinError()
    try:
        yield lambda: kernel.WaitForSingleObject(wintypes.HANDLE(handle), 0) == 258
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


@contextmanager
def game_session(pid, ipc):
    with watch_game(pid) as running:
        ipc.mkdir(mode=0o700)
        try:
            yield running
        finally:
            for receipt in ipc.glob("awards-*.txt"):
                remove_if_present(receipt)
            for name in ("state.txt", "state.tmp", "command.txt", "room.txt", "room.tmp", "invite.txt", "invite.tmp",
                         "directory.txt", "directory.tmp", "activity.txt", "activity.tmp",
                         "favorite.txt", "favorite.tmp", "favorite-result.txt", "favorite-result.tmp"):
                remove_if_present(ipc / name)
            ipc.rmdir()


def self_test():
    # The packaged Windows helper has no console. On Mac, print before every
    # potentially blocking step so a stalled test can be diagnosed in Terminal.
    def report(message):
        if sys.stdout is not None:
            print("Match Lab:", message, flush=True)

    if sys.platform == "darwin":
        report("Loading the local certificate bundle...")
        mac_https()
    report("Generating a test QR code...")
    size, bits = matrix(make_url("ab" * 32, 4, 1797379912))
    if not (0 < size < 100 and len(bits) == size**2):
        report("QR code test failed.")
        return 1
    report("Checking login Keychain and encryption..." if sys.platform == "darwin"
           else "Checking encrypted storage...")
    if protect(protect(b"test"), True) != b"test":
        report("Encrypted storage test failed.")
        return 1
    if getattr(sys, "frozen", False) and os.environ.get("STRIKERS_MATCH_VIDEO") != "0":
        report("Checking the bundled replay encoder...")
        import match_video
        exe = match_video.encoder()
        if not exe or not Path(exe).resolve().is_relative_to(Path(sys._MEIPASS).resolve()):
            report("Bundled replay encoder missing.")
            return 1
        film = match_video.Buffer(exe)
        try:
            pixels = bytes(match_video.STRIDE-64)
            for frame in range(50):
                film.process.stdin.write(pixels)
                film.times.append(frame*4)
        finally:
            complete = film.finish()
        cuts = [dict(start=t-32,t=t,end=t+32) for t in (40,156)]
        movie = film.edit(exe,cuts) if complete else None
        if not movie or len(movie["markers"]) != 2:
            report("Could not assemble an edited clip.")
            return 1
    report("Offline self-test passed.")
    return 0


def main():
    if sys.platform != "win32":
        os.umask(0o077)
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    if getattr(sys, "frozen", False) and len(sys.argv) == 1:
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-dir", type=Path)
    parser.add_argument("--attach", type=int, metavar="GAME_PID")
    parser.add_argument("path", type=Path, help="game executable, or private session folder with --attach")
    args = parser.parse_args()
    if getattr(sys, "frozen", False) and not args.attach:
        # Only the source launcher accepts an executable.
        return 0
    folder = args.user_dir / "match-history" if args.user_dir else history_folder()
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32" and not getattr(sys, "frozen", False):
        sys.path.append(str(Path(os.environ["LOCALAPPDATA"]) / "Strikers Match Lab/python"))
    with (folder / "link.lock").open("a+b") as lock:
        try:
            if sys.platform != "win32":
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise SystemExit("Match Lab is already running. Close the other linked game first.")
        if args.attach:
            with game_session(args.attach, args.path) as running:
                Companion(folder, args.path).monitor(running)
            return 0
        with tempfile.TemporaryDirectory() as temp:
            print("Match Lab is running. Keep this window open. Press F8 on the main menu.")
            return Companion(folder, Path(temp)).run(args.path.resolve())


if __name__ == "__main__":
    sys.exit(main())
