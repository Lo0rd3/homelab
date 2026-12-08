#!/usr/bin/env python3
"""Fail-closed autobrr admission command and localhost webhook. Standard library only."""

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import hashlib
import hmac
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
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


CEILING = 35_000_000_000
HEADROOM = 5_000_000_000
MAXIMUM = 16_000_000_000
PILOT_LIMIT = 2
CATEGORY = "autobrr-ratio"


class Rejected(Exception):
    pass


@dataclass(frozen=True)
class TorrentCommitment:
    size: int
    remaining: int
    day: str
    overlap_files: tuple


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
        cookies = CookieJar()
        opener = build_opener(ProxyHandler({}), NoRedirect(),
                              HTTPCookieProcessor(cookies))
        # Never follow redirects with credentials or print client responses.
        def request(path, data=None, statuses=(200,)):
            url = self.config["qbittorrent_url"].rstrip("/") + "/api/v2" + path
            with opener.open(Request(url, data=data), timeout=10) as response:
                require(response.url == url and response.status in statuses, "client-error")
                return response.status, response.read(16_000_001)

        body = urlencode({k: self.auth[k] for k in ("username", "password")}).encode()
        status, reply = request("/auth/login", body, statuses=(200, 204))
        require(((status == 200 and reply == b"Ok.") or (status == 204 and not reply))
                and any(cookie.name == "SID" and cookie.value for cookie in cookies),
                "client-authentication")
        _, raw = request("/torrents/info")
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
            require(torrent["has_metadata"] is True, "unknown-torrent-metadata")
            incomplete_path = ratio_path + "/.incomplete"
            require(torrent["download_path"] in ("", ratio_path, incomplete_path),
                    "unknown-payload-ownership")
            content = torrent["content_path"]
            require(isinstance(content, str) and "\0" not in content
                    and "\\" not in content and Path(content).is_absolute()
                    and str(Path(content)) == content
                    and ".." not in Path(content).parts
                    and (content == ratio_path or content.startswith(ratio_path + "/")),
                    "unknown-payload-ownership")
            base = incomplete_path if (
                content == incomplete_path or content.startswith(incomplete_path + "/")
            ) else ratio_path
            _, raw_files = request("/torrents/files?" + urlencode({"hash": key}))
            require(len(raw_files) <= 16_000_000, "client-error")
            files = json.loads(raw_files, object_pairs_hook=unique_fields)
            require(isinstance(files, list) and files, "unknown-torrent-metadata")
            names, indexes, declared = set(), set(), []
            fully_complete = remaining == 0
            for entry in files:
                require(isinstance(entry, dict), "invalid-file-metadata")
                name = entry["name"]
                require(isinstance(name, str) and name and not name.startswith("/")
                        and "\0" not in name and "\\" not in name
                        and all(part not in ("", ".", "..") for part in name.split("/")),
                        "invalid-file-metadata")
                index = integer(entry["index"])
                length = integer(entry["size"])
                priority = entry["priority"]
                progress = entry["progress"]
                require(name not in names and index not in indexes
                        and type(priority) is int and priority in (0, 1, 6, 7)
                        and type(progress) in (int, float)
                        and math.isfinite(progress) and 0 <= progress <= 1,
                        "invalid-file-metadata")
                require((Path(base) / name).is_relative_to(content),
                        "unknown-payload-ownership")
                names.add(name)
                indexes.add(index)
                declared.append((name, length))
                fully_complete = fully_complete and priority > 0 and progress == 1
            # Padding can make the full reservation larger than the exposed files.
            require(0 < sum(length for _, length in declared) <= size,
                    "invalid-file-metadata")
            overlap = tuple(sorted(declared)) if (
                fully_complete and base == ratio_path
            ) else ()
            ratio[key] = TorrentCommitment(size, remaining, day, overlap)
        return ratio

    def retained(self, inventory):
        """Credit only exact, completed API file paths with confirmed inodes."""
        require(self.downloads.is_dir() and not self.downloads.is_symlink(),
                "filesystem-error")
        protected = ("autobrr-ratio", "cross-seeds")
        expected = {}
        for torrent in inventory.values():
            for name, length in torrent.overlap_files:
                path = ("autobrr-ratio", *name.split("/"))
                require(path not in expected or expected[path] == length,
                        "ambiguous-payload-ownership")
                expected[path] = length
        links = Counter()
        charged = {}
        overlap = set()
        observed_paths = []

        def fingerprint(metadata):
            return (metadata.st_dev, metadata.st_ino, metadata.st_size,
                    metadata.st_nlink, metadata.st_mtime_ns, metadata.st_ctime_ns)

        def visit(directory, device, relative=(), account_payload=False):
            with os.scandir(directory) as entries:
                for entry in entries:
                    meta = entry.stat(follow_symlinks=False)
                    require(meta.st_dev == device, "unknown-payload-ownership")
                    if stat.S_ISDIR(meta.st_mode):
                        fd = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                     dir_fd=directory)
                        try:
                            opened = os.fstat(fd)
                            require((opened.st_dev, opened.st_ino) ==
                                    (meta.st_dev, meta.st_ino), "filesystem-changed")
                            visit(fd, device, (*relative, entry.name), account_payload)
                        finally:
                            os.close(fd)
                    else:
                        require(stat.S_ISREG(meta.st_mode), "unknown-payload-ownership")
                        fd = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                     dir_fd=directory)
                        try:
                            require(fingerprint(os.fstat(fd)) == fingerprint(meta),
                                    "filesystem-changed")
                        finally:
                            os.close(fd)
                        key = (meta.st_dev, meta.st_ino)
                        links[key] += 1
                        path = (*relative, entry.name)
                        if account_payload and path[0] in protected:
                            require(key not in charged or charged[key] ==
                                    (meta.st_size, meta.st_nlink), "filesystem-changed")
                            charged[key] = (meta.st_size, meta.st_nlink)
                        if account_payload and path in expected:
                            require(meta.st_size == expected[path], "invalid-payload-size")
                            overlap.add(key)
                            observed_paths.append((path, fingerprint(meta)))

        root = os.open(self.downloads, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            device = os.fstat(root).st_dev
            for name in protected:
                meta = os.stat(name, dir_fd=root, follow_symlinks=False)
                require(stat.S_ISDIR(meta.st_mode) and meta.st_dev == device,
                        "filesystem-error")
            visit(root, device, account_payload=True)
            # Count known library hardlinks without charging unrelated library data.
            for name in ("movies", "tv"):
                fd = os.open(self.downloads.parent / name,
                             os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    require(os.fstat(fd).st_dev == device, "unknown-payload-ownership")
                    visit(fd, device)
                finally:
                    os.close(fd)
            # Reopen through directory descriptors, never through a substituted symlink.
            for path, before in observed_paths:
                parent = os.dup(root)
                try:
                    for part in path[:-1]:
                        child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                        dir_fd=parent)
                        os.close(parent)
                        parent = child
                    fd = os.open(path[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                 dir_fd=parent)
                    try:
                        require(fingerprint(os.fstat(fd)) == before, "filesystem-changed")
                    finally:
                        os.close(fd)
                finally:
                    os.close(parent)
        finally:
            os.close(root)
        require(all(links[key] == count for key, (_, count) in charged.items()),
                "unknown-hardlink-ownership")
        # Unmapped, incomplete, transformed, and historical data keep their full charge.
        return sum(size for key, (size, _) in charged.items() if key not in overlap)

    def snapshot(self, state):
        inventory = self.inventory()
        retained = self.retained(inventory)
        require(inventory == self.inventory(), "client-inventory-changed")
        for key, torrent in inventory.items():
            if key not in state["records"]:
                state["records"][key] = {
                    "size": torrent.size, "day": torrent.day, "status": "added",
                }
        for key, record in state["records"].items():
            if key in inventory:
                require(record["status"] in ("pending", "added")
                        and record["size"] == inventory[key].size, "inventory-mismatch")
                if record["status"] == "pending":
                    record["status"] = "added"
                    # Charge a delayed addition to the day it was observed.
                    record["day"] = max(record["day"], self.today())
        committed = retained + sum(torrent.size for torrent in inventory.values())
        remaining = sum(torrent.remaining for torrent in inventory.values())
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
            # Keep the pilot to two successful additions. Client removal and
            # elapsed time do not prove that retained payload is safe to forget.
            require(sum(r["status"] == "added" for r in state["records"].values())
                    < PILOT_LIMIT, "pilot-torrent-limit")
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
