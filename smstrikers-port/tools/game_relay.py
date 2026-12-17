"""Short-lived, two-player UDP relay pilot. No public directory or arbitrary targets."""
import argparse
import hashlib
import hmac
import ipaddress
from pathlib import Path
import secrets
import socket
import time

MAX_PACKET = 1200 + 33


def sign(key, body):
    return body + hashlib.blake2b(body, key=key, digest_size=16).digest()


class Peer:
    def __init__(self):
        self.key = secrets.token_bytes(32)
        self.address = None
        self.top = self.sent = 0
        self.seen = set()
        self.last = 0
        self.bucket = -1
        self.packets = 0

    def accept(self, seq, addr, now):
        if int(now) != self.bucket:
            self.bucket, self.packets = int(now), 0
        if self.packets >= 350 or not seq or seq in self.seen or seq + 64 < self.top:
            return False
        if self.address != addr and self.address is not None:
            # Never retarget a live peer. Allow reconnects after the old socket expires.
            if now - self.last < 8 or seq <= self.top:
                return False
        self.top = max(self.top, seq)
        self.seen = {n for n in self.seen if n + 64 >= self.top}
        self.seen.add(seq)
        self.packets += 1
        self.last, self.address = now, addr
        return True


class Pair:
    def __init__(self, now, seconds=3600, budget=128 << 20):
        self.id = secrets.token_bytes(8)
        self.peers = {b"H": Peer(), b"G": Peer()}
        self.end = now + seconds
        self.expires = int(time.time()) + seconds
        self.budget = budget
        self.forwarded = 0

    def passes(self, server, direct=None):
        host, guest = (f"{self.expires},{server}," + self.id.hex() + p.key.hex() for p in self.peers.values())
        return host, guest + "," + (direct or server)

    def route(self, packet, addr, now):
        if now >= self.end or not 33 <= len(packet) <= MAX_PACKET or len(packet) > self.budget:
            return None
        role = packet[:1]
        sender = self.peers.get(role)
        if not sender or packet[1:9] != self.id or not hmac.compare_digest(
                sign(sender.key, packet[:-16]), packet):
            return None
        seq = int.from_bytes(packet[9:17], "little")
        if not sender.accept(seq, addr, now):
            return None
        data = packet[17:-16]
        if data:
            role = b"G" if role == b"H" else b"H"
        recipient = self.peers[role]
        if recipient.address is None or now - recipient.last >= 8:
            return None
        self.budget -= len(packet)
        self.forwarded += bool(data)
        recipient.sent += 1
        body = role.lower() + self.id + recipient.sent.to_bytes(8, "little") + data
        return sign(recipient.key, body), recipient.address

    def serve(self, sock, stop=None):
        sock.settimeout(.25)
        while time.monotonic() < self.end and self.budget >= 33 and not (stop and stop.is_set()):
            try:
                packet, addr = sock.recvfrom(MAX_PACKET + 1)
                result = self.route(packet, addr, time.monotonic())
                if result:
                    sock.sendto(*result)
            except (TimeoutError, socket.timeout, ConnectionError):
                continue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", type=ipaddress.IPv4Address, default="127.0.0.1")
    parser.add_argument("--public", type=ipaddress.IPv4Address)
    parser.add_argument("--port", type=int, default=41220)
    parser.add_argument("--direct", help="Host IPv4:port to try before relay")
    parser.add_argument("--minutes", type=int, default=60)
    parser.add_argument("--mib", type=int, default=128)
    parser.add_argument("--passes", type=Path, required=True, help="New private folder outside the repository")
    args = parser.parse_args()
    if not (1 <= args.minutes <= 120 and 1 <= args.mib <= 512 and 1024 <= args.port <= 65535):
        parser.error("Use 1-120 minutes, 1-512 MiB and an unprivileged port")
    if not args.bind.is_loopback and not args.public:
        parser.error("Specify the relay public IPv4 address")
    if args.direct:
        ip, _, port = args.direct.partition(":")
        if not port.isdecimal() or not 1 <= int(port) <= 65535:
            parser.error("Invalid direct port")
        args.direct = f"{ipaddress.IPv4Address(ip)}:{int(port)}"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((str(args.bind), args.port))
        pair = Pair(time.monotonic(), args.minutes * 60, args.mib << 20)
        server = f"{args.public or args.bind}:{args.port}"
        args.passes.mkdir(mode=0o700)
        for role, value in zip(("host", "guest"), pair.passes(server, args.direct)):
            (args.passes / f"relay-{role}.pass").write_text(value + "\n", encoding="ascii")
        print(f"One pair ready for {args.minutes} min, {args.mib} MiB maximum output. "
              f"Join {args.direct or server}. Keep both pass files private.", flush=True)
        try:
            pair.serve(sock)
        except KeyboardInterrupt:
            pass
        print(f"Relay stopped. Forwarded {pair.forwarded} game packets.")


if __name__ == "__main__":
    main()
