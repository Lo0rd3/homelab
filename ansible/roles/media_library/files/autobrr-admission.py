#!/usr/bin/env python3
"""Fail-closed autobrr admission command and localhost webhook. Standard library only."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import fcntl
import hashlib
import hmac
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from urllib.parse import urlencode, urlsplit
from urllib.request import (
    build_opener, HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request,
)
from zoneinfo import ZoneInfo


CEILING = 25_000_000_000
HEADROOM = 5_000_000_000
MAXIMUM = 1_000_000_000
CATEGORY = "autobrr-ratio"


class Rejected(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise Rejected("client-redirect")


def require(condition, reason):
    if not condition:
        raise Rejected(reason)


def integer(value, minimum=0):
    require(type(value) is int and value >= minimum, "invalid-size")
    return value


def infohash(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}", value),
            "invalid-hash")
    return value


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate-json-field")
        result[key] = value
    return result


def protected_json(path):
    path = Path(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
        metadata = os.fstat(stream.fileno())
        require(stat.S_ISREG(metadata.st_mode) and not metadata.st_mode & 0o027
                and metadata.st_uid in (0, os.getuid()), "unprotected-file")
        return json.load(stream, object_pairs_hook=unique_fields)


def atomic(path, value):
    """Persist file and directory before reporting approval."""
    path = Path(path)
    require(not path.is_symlink(), "unsafe-state")
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".admission-")
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Admission:
    def __init__(self, path):
        config = protected_json(path)
        require(set(config) == {
            "downloads", "state_directory", "runtime_directory", "auth_file",
            "qbittorrent_url", "timezone",
        }, "invalid-configuration")
        for key in ("downloads", "state_directory", "runtime_directory", "auth_file"):
            require(Path(config[key]).is_absolute(), "invalid-configuration")
        self.config = config
        self.zone = ZoneInfo(config["timezone"])
        url = urlsplit(config["qbittorrent_url"])
        require(url.scheme == "http" and url.hostname in ("127.0.0.1", "192.168.1.6")
                and url.port and not url.username and not url.password
                and url.path in ("", "/") and not url.query and not url.fragment,
                "invalid-client-url")
        self.auth = protected_json(config["auth_file"])
        require(set(self.auth) == {"username", "password", "webhook_token"}
                and all(isinstance(v, str) and v for v in self.auth.values())
                and re.fullmatch(r"[a-f0-9]{64}", self.auth["webhook_token"]),
                "invalid-authentication")
        self.downloads = Path(config["downloads"])
        self.directory = Path(config["state_directory"])
        self.runtime = Path(config["runtime_directory"])
        for path in (self.directory, self.runtime):
            meta = path.lstat()
            require(stat.S_ISDIR(meta.st_mode) and stat.S_IMODE(meta.st_mode) == 0o700
                    and meta.st_uid == os.getuid(), "unsafe-state-directory")
        self.path = self.directory / "state.json"
        self.marker = self.runtime / "reconciled.json"

    def fingerprint(self):
        return hashlib.sha256(self.path.read_bytes()).hexdigest()

    def save(self, state, reconciled=False):
        atomic(self.path, state)
        if reconciled:
            atomic(self.marker, {"fingerprint": self.fingerprint()})

    def load(self):
        state = protected_json(self.path)
        require(set(state) == {"version", "observed_since", "active", "records"}
                and type(state["version"]) is int and state["version"] == 1
                and type(state["active"]) is bool
                and isinstance(state["records"], dict), "invalid-state")
        if state["observed_since"] is not None:
            self.timestamp(state["observed_since"])
        for key, record in state["records"].items():
            infohash(key)
            require(set(record) == {"size", "day", "status"}
                    and record["status"] in ("pending", "added", "failed", "abandoned"),
                    "invalid-state")
            integer(record["size"], 1)
            require(record["status"] != "pending" or record["size"] <= MAXIMUM,
                    "invalid-state")
            require(re.fullmatch(r"\d{4}-\d{2}-\d{2}", record["day"]), "invalid-state")
            datetime.strptime(record["day"], "%Y-%m-%d")
        return state

    @staticmethod
    def timestamp(value):
        result = datetime.fromisoformat(value)
        require(result.tzinfo is not None, "invalid-observation")
        return result

    def inventory(self):
        opener = build_opener(ProxyHandler({}), NoRedirect(),
                              HTTPCookieProcessor(CookieJar()))
        # Never follow redirects with credentials or print client responses.
        def request(path, data=None):
            url = self.config["qbittorrent_url"].rstrip("/") + "/api/v2" + path
            with opener.open(Request(url, data=data), timeout=10) as response:
                require(response.url == url and response.status == 200, "client-error")
                return response.read(16_000_001)

        body = urlencode({k: self.auth[k] for k in ("username", "password")}).encode()
        require(request("/auth/login", body) == b"Ok.", "client-authentication")
        raw = request("/torrents/info")
        require(len(raw) <= 16_000_000, "client-error")
        torrents = json.loads(raw, object_pairs_hook=unique_fields)
        require(isinstance(torrents, list), "invalid-inventory")
        ratio = {}
        for torrent in torrents:
            require(isinstance(torrent, dict), "invalid-inventory")
            category = torrent["category"]
            path = torrent["save_path"]
            require(isinstance(category, str) and isinstance(path, str),
                    "invalid-inventory")
            ratio_path = "/data/downloads/autobrr-ratio"
            in_ratio = path == ratio_path or path.startswith(ratio_path + "/")
            require((category == CATEGORY) == in_ratio
                    and (category != CATEGORY or path == ratio_path),
                    "unknown-payload-ownership")
            if category != CATEGORY:
                continue
            key = infohash(torrent["hash"])
            require(key not in ratio, "invalid-inventory")
            size = integer(torrent["total_size"], 1)
            remaining = integer(torrent["amount_left"])
            require(remaining <= size, "invalid-inventory")
            added_on = integer(torrent["added_on"], 1)
            require(added_on <= datetime.now(timezone.utc).timestamp(), "invalid-inventory")
            day = datetime.fromtimestamp(added_on, self.zone).date().isoformat()
            ratio[key] = (size, remaining, day)
        return ratio

    def retained(self):
        """Charge all cross-seed data, not an ownership guess after a Restore."""
        require(self.downloads.is_dir() and not self.downloads.is_symlink(),
                "filesystem-error")
        device = self.downloads.stat().st_dev
        protected = ("autobrr-ratio", "cross-seeds")
        for name in protected:
            path = self.downloads / name
            require(path.is_dir() and not path.is_symlink(), "filesystem-error")
        links = Counter()
        charged = {}

        def visit(directory, account_payload=False):
            with os.scandir(directory) as entries:
                for entry in entries:
                    meta = entry.stat(follow_symlinks=False)
                    require(meta.st_dev == device, "unknown-payload-ownership")
                    if stat.S_ISDIR(meta.st_mode):
                        visit(Path(entry.path), account_payload)
                    else:
                        require(stat.S_ISREG(meta.st_mode), "unknown-payload-ownership")
                        key = (meta.st_dev, meta.st_ino)
                        links[key] += 1
                        if (account_payload
                                and Path(entry.path).relative_to(self.downloads).parts[0]
                                in protected):
                            charged[key] = (meta.st_size, meta.st_nlink)

        visit(self.downloads, account_payload=True)
        # Library imports already hardlink the download files. Inspect those
        # known roots for ownership without charging unrelated library payload.
        for name in ("movies", "tv"):
            path = self.downloads.parent / name
            metadata = path.lstat()
            require(stat.S_ISDIR(metadata.st_mode) and metadata.st_dev == device,
                    "unknown-payload-ownership")
            visit(path)
        require(all(links[key] == count for key, (_, count) in charged.items()),
                "unknown-hardlink-ownership")
        # Logical length is conservative for sparse files and preallocation.
        return sum(size for size, _ in charged.values())

    def snapshot(self, state):
        inventory = self.inventory()
        retained = self.retained()
        for key, (size, _, day) in inventory.items():
            if key not in state["records"]:
                state["records"][key] = {"size": size, "day": day, "status": "added"}
        for key, record in state["records"].items():
            if key in inventory:
                require(record["status"] in ("pending", "added")
                        and record["size"] == inventory[key][0], "inventory-mismatch")
                if record["status"] == "pending":
                    record["status"] = "added"
                    # Charge a delayed addition to the day it was observed.
                    record["day"] = max(record["day"], self.today())
        # Sum rather than subtract unknown shared payload. This can double charge
        # materialized data, but cannot free capacity on a mistaken association.
        committed = retained + sum(size for size, _, _ in inventory.values())
        remaining = sum(left for _, left, _ in inventory.values())
        for record in state["records"].values():
            if record["status"] == "pending":
                committed += record["size"]
                remaining += record["size"]
        # A disappeared client torrent does not prove its payload or hardlinks
        # disappeared. Keep the historical commitment without an expiry.
        committed += sum(record["size"] for key, record in state["records"].items()
                         if record["status"] == "added" and key not in inventory)
        disk = os.statvfs(self.downloads)
        available = disk.f_bavail * disk.f_frsize
        return inventory, committed, remaining, available

    def today(self):
        return datetime.now(self.zone).date().isoformat()

    def reconciled(self):
        require(self.marker.exists()
                and protected_json(self.marker) == {"fingerprint": self.fingerprint()},
                "reconciliation-required")

    def execute(self, args, candidate=None):
        fd = os.open(self.directory / "lock",
                     os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as lock:
            metadata = os.fstat(lock.fileno())
            require(stat.S_ISREG(metadata.st_mode) and metadata.st_nlink == 1
                    and metadata.st_uid == os.getuid()
                    and stat.S_IMODE(metadata.st_mode) == 0o600, "unsafe-lock")
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.command == "init":
                require(not self.path.exists(), "state-already-exists")
                self.save({"version": 1, "observed_since": None,
                           "active": False, "records": {}})
                return {"result": "initialized"}
            state = self.load()
            if args.command == "disable":
                state["active"] = False
                self.save(state)
                return {"result": "disabled"}
            if args.command == "observe":
                require(not state["active"], "disable-first")
                since = args.since or datetime.now(timezone.utc).isoformat()
                require(not args.since or args.confirm_test_only, "test-attestation-required")
                require(self.timestamp(since) <= datetime.now(timezone.utc),
                        "invalid-observation")
                state["observed_since"] = since
                self.save(state)
                return {"result": "observation-recorded"}
            if args.command in ("activate", "check"):
                self.reconciled()
            inventory, committed, remaining, available = self.snapshot(state)
            if args.command in ("check", "activate"):
                self.save(state, reconciled=True)
            summary = {"committed_bytes": committed, "remaining_bytes": remaining,
                       "available_bytes": available}
            if args.command == "reconcile":
                require(args.confirm_inventory, "inventory-attestation-required")
                state["active"] = False
                self.save(state, reconciled=True)
                return {"result": "reconciled-inactive", **summary}
            if args.command == "status":
                return {"result": "status", "active": state["active"],
                        "records": state["records"], **summary}
            if args.command == "resolve":
                require(not state["active"] and args.confirm_action_disabled,
                        "disable-and-cancel-action-first")
                require(args.outcome in ("failed", "abandoned"), "invalid-outcome")
                key = infohash(args.hash)
                require(key not in inventory and key in state["records"]
                        and state["records"][key]["status"] == "pending",
                        "resolution-not-proven")
                state["records"][key]["status"] = args.outcome
                self.save(state)
                return {"result": "resolved-reconciliation-required"}
            if args.command == "recover":
                require(not state["active"] and args.confirm_history, "history-audit-required")
                key = infohash(args.hash)
                size = integer(args.size, 1)
                require(size <= MAXIMUM and key not in state["records"],
                        "invalid-recovery-record")
                # Recovery only adds commitments. It never frees capacity.
                state["records"][key] = {"size": size, "day": self.today(), "status": "added"}
                self.save(state)
                return {"result": "history-recovered-reconciliation-required"}
            if args.command == "activate":
                require(args.confirm_policy, "policy-approval-required")
                require(state["observed_since"] is not None
                        and (datetime.now(timezone.utc)
                             - self.timestamp(state["observed_since"])).total_seconds()
                        >= 172800, "observation-incomplete")
                require(not any(r["status"] == "pending"
                                for r in state["records"].values()), "unresolved-addition")
                require(committed <= CEILING and available - remaining >= HEADROOM,
                        "capacity-exhausted")
                state["active"] = True
                self.save(state, reconciled=True)
                return {"result": "activated", **summary}
            require(args.command == "check" and state["active"], "admissions-disabled")
            require(isinstance(candidate, dict) and set(candidate) == {
                "hash", "size", "indexer", "announce_type", "freeleech",
                "freeleech_percent",
            }, "invalid-candidate")
            require(candidate["indexer"] == "torrentleech"
                    and candidate["announce_type"] == "NEW"
                    and candidate["freeleech"] is True
                    and type(candidate["freeleech_percent"]) is int
                    and candidate["freeleech_percent"] == 100, "unverified-freeleech")
            key = infohash(candidate["hash"])
            size = integer(candidate["size"], 1)
            require(size <= MAXIMUM, "release-too-large")
            require(key not in state["records"] and key not in inventory,
                    "duplicate-candidate")
            require(not any(r["status"] == "pending"
                            for r in state["records"].values()), "unresolved-addition")
            require(not any(r["day"] == self.today() and r["status"] == "added"
                            for r in state["records"].values()), "daily-limit")
            require(committed + size <= CEILING, "budget-exhausted")
            require(available - remaining - size >= HEADROOM, "physical-headroom")
            state["records"][key] = {"size": size, "day": self.today(), "status": "pending"}
            self.save(state, reconciled=True)
            return {"result": "admit", **summary, "reserved_bytes": size}


def safe_execute(admission, args, candidate=None):
    try:
        return 0, admission.execute(args, candidate)
    except Rejected as error:
        return 1, {"result": "reject", "reason": str(error)}
    except Exception:
        # Never include paths, response bodies, credentials, or raw exceptions.
        return 1, {"result": "reject", "reason": "invalid-or-unavailable-input"}


def serve(admission, args):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *unused):
            pass

        def do_POST(self):
            code, result = 1, {"result": "reject", "reason": "invalid-request"}
            try:
                require(self.path == "/check"
                        and hmac.compare_digest(self.headers.get("X-Admission-Token", ""),
                                                admission.auth["webhook_token"]),
                        "authentication-required")
                self.connection.settimeout(10)
                body = bytearray()
                if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                    require("Content-Length" not in self.headers, "invalid-request")
                    while True:
                        line = self.rfile.readline(32)
                        require(line.endswith(b"\r\n"), "invalid-request")
                        length = int(line.strip(), 16)
                        require(0 <= length <= 4096 - len(body), "invalid-request")
                        if length == 0:
                            require(self.rfile.readline(3) == b"\r\n", "invalid-request")
                            break
                        body.extend(self.rfile.read(length))
                        require(self.rfile.read(2) == b"\r\n", "invalid-request")
                else:
                    require("Transfer-Encoding" not in self.headers, "invalid-request")
                    length = int(self.headers["Content-Length"])
                    require(0 < length <= 4096, "invalid-request")
                    body.extend(self.rfile.read(length))
                candidate = json.loads(body, object_pairs_hook=unique_fields)
                args.command = "check"
                code, result = safe_execute(admission, args, candidate)
            except Exception:
                pass
            self.send_response(200 if code == 0 else 403)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())

    require(0 <= args.port <= 65535, "invalid-port")
    server = HTTPServer(("127.0.0.1", args.port), Handler)
    server.timeout = 10
    print(json.dumps({"result": "listening", "port": server.server_port}), flush=True)
    server.serve_forever()


def main():
    os.umask(0o077)
    class Parser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, '{"result":"reject","reason":"invalid-command"}\n')

    parser = Parser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("command", choices=(
        "init", "observe", "reconcile", "activate", "disable", "check",
        "status", "resolve", "recover", "serve",
    ))
    parser.add_argument("--since")
    parser.add_argument("--confirm-test-only", action="store_true")
    parser.add_argument("--confirm-policy", action="store_true")
    parser.add_argument("--confirm-inventory", action="store_true")
    parser.add_argument("--confirm-history", action="store_true")
    parser.add_argument("--hash")
    parser.add_argument("--size", type=int)
    parser.add_argument("--port", type=int, default=7475)
    parser.add_argument("--outcome", choices=("failed", "abandoned"))
    parser.add_argument("--confirm-action-disabled", action="store_true")
    args = parser.parse_args()
    try:
        admission = Admission(args.config)
        if args.command == "serve":
            serve(admission, args)
            return 0
        candidate = (json.loads(sys.stdin.read(4097), object_pairs_hook=unique_fields)
                     if args.command == "check" else None)
        code, result = safe_execute(admission, args, candidate)
    except Exception:
        code, result = 1, {"result": "reject", "reason": "invalid-or-unavailable-input"}
    print(json.dumps(result, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
