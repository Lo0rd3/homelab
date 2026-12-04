#!/usr/bin/env python3
"""Print allowlisted Media Service diagnostics without response text."""

import argparse
import json
import os
import re
import stat
import sys
import urllib.error
import urllib.request


ENDPOINTS = {
    "prowlarr": "https://prowlarr.idios/api/v1/indexer",
    "bazarr": "https://bazarr.idios/api/system/settings",
}
MAX_RESPONSE_BYTES = 1024 * 1024


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default error output echoes untrusted argument values.
        raise ValueError


class RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def read_key(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)
        ):
            raise ValueError
        key = source.read(35)
        if not re.fullmatch(rb"[0-9a-fA-F]{32}(?:\r?\n)?", key):
            raise ValueError
        return key[:32].decode("ascii")


def summarize(service, payload):
    if service == "prowlarr":
        if not isinstance(payload, list) or any(
            not isinstance(item, dict) or type(item.get("enable")) is not bool
            for item in payload
        ):
            raise ValueError
        return {
            "service": "prowlarr",
            "indexers_total": len(payload),
            "indexers_enabled": sum(item["enable"] for item in payload),
        }
    if not isinstance(payload, dict) or not isinstance(payload.get("general"), dict):
        raise ValueError
    general = payload["general"]
    if (
        type(general.get("use_sonarr")) is not bool
        or type(general.get("use_radarr")) is not bool
        or not isinstance(general.get("enabled_providers"), list)
        or any(not isinstance(item, str) for item in general["enabled_providers"])
    ):
        raise ValueError
    return {
        "service": "bazarr",
        "sonarr_enabled": general["use_sonarr"],
        "radarr_enabled": general["use_radarr"],
        "providers_enabled": len(general["enabled_providers"]),
    }


def main(argv=None, *, open_url=None, stdout=None, stderr=None):
    """Run the CLI. open_url is the transport boundary for offline tests."""
    stdout = stdout if stdout is not None else sys.stdout
    stderr = stderr if stderr is not None else sys.stderr
    parser = SafeArgumentParser(
        prog="service_diagnostics.py", description=__doc__, allow_abbrev=False,
    )
    parser.add_argument("service", choices=ENDPOINTS)
    parser.add_argument("--credential-file", required=True)
    try:
        args = parser.parse_args(argv)
    except Exception:
        print("diagnostic failed: invalid_arguments", file=stderr)
        return 2
    try:
        key = read_key(args.credential_file)
    except Exception:
        print("diagnostic failed: credential_file", file=stderr)
        return 1
    request = urllib.request.Request(
        ENDPOINTS[args.service], headers={"X-Api-Key": key, "Accept": "application/json"},
    )
    try:
        if open_url is None:
            open_url = urllib.request.build_opener(
                urllib.request.ProxyHandler({}), RejectRedirects(),
            ).open
        with open_url(request, timeout=10) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except Exception as error:
        # HTTPError owns a response stream. Close it without reading its body.
        if isinstance(error, urllib.error.HTTPError):
            try:
                error.close()
            except Exception:
                pass
        print("diagnostic failed: request_failed", file=stderr)
        return 1
    try:
        if len(body) > MAX_RESPONSE_BYTES:
            raise ValueError
        payload = json.loads(body)
        result = summarize(args.service, payload)
    except Exception:
        print("diagnostic failed: invalid_response", file=stderr)
        return 1
    print(json.dumps(result, sort_keys=True), file=stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
