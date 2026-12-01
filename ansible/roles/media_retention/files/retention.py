#!/usr/bin/env python3
"""Media retention policy and runner."""

import argparse
import datetime
import json
import os
import tempfile
import time
import urllib.parse
import urllib.request


DAY = 86400
REPORT_DAYS = 7
WATCH_DELAY = 5 * DAY


def is_eligible(item):
    watched_by = set(item["watched_by"])
    accounts = set(item["accounts"])
    return bool(accounts) and watched_by >= accounts and (
        item["now"] - item["watched_at"] >= WATCH_DELAY
    )


def eligibility_record(dates, account_ids, now):
    return {
        "watched_by": dates,
        "accounts": account_ids,
        "watched_at": max(dates.values(), default=0),
        "now": now,
    }


def seasons_outside_buffer(seasons, full_seasons):
    requested = sorted(
        number for number, season in seasons.items() if season["requested"]
    )
    protected = set(requested)
    if requested:
        start = requested[0]
        preceding = [
            number for number in full_seasons
            if number < start and number in seasons
        ]
        if preceding:
            protected.add(max(preceding))
        following = [
            number for number in full_seasons
            if number > requested[-1] and number in seasons
        ]
        if following:
            protected.add(min(following))
    return {
        number for number in seasons
        if number not in protected and not seasons[number]["requested"]
    }


def atomic_json(path, value):
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".retention-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(value, output, indent=2, sort_keys=True)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def publish_metrics(path, mode, failures, deleted, last_success, last_failure):
    contents = (
        "# HELP homelab_media_retention_mode Current mode, report or active.\n"
        "# TYPE homelab_media_retention_mode gauge\n"
        f'homelab_media_retention_mode{{mode="{mode}"}} 1\n'
        "# HELP homelab_media_retention_failures_total Failed retention runs.\n"
        "# TYPE homelab_media_retention_failures_total counter\n"
        f"homelab_media_retention_failures_total {failures}\n"
        "# HELP homelab_media_retention_deletions_total Files removed through Arr.\n"
        "# TYPE homelab_media_retention_deletions_total counter\n"
        f"homelab_media_retention_deletions_total {deleted}\n"
        f"homelab_media_retention_last_success_timestamp_seconds {int(last_success)}\n"
        f"homelab_media_retention_last_failure_timestamp_seconds {int(last_failure)}\n"
    )
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o755, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".retention-metrics-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(contents)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class API:
    def __init__(self, base, key):
        self.base, self.key = base.rstrip("/"), key

    def call(self, method, path):
        request = urllib.request.Request(
            self.base + path, method=method,
            headers={"X-Api-Key": self.key},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response) if method != "DELETE" else None


def read_secrets(path):
    with open(path, encoding="utf-8") as source:
        return dict(line.strip().split("=", 1) for line in source
                    if line.strip() and not line.lstrip().startswith("#") and "=" in line)


def gather_watches(jellyfin, accounts):
    result = {}
    query = urllib.parse.urlencode({
        "Recursive": "true", "IncludeItemTypes": "Movie,Episode",
        "Fields": "Path,UserData", "Filters": "IsPlayed", "Limit": "10000",
    })
    for account in accounts:
        response = jellyfin.call("GET", f"/Users/{account['Id']}/Items?{query}")
        for item in response["Items"]:
            user_data = item.get("UserData", {})
            if not user_data.get("Played") or not user_data.get("LastPlayedDate"):
                continue
            timestamp = datetime.datetime.fromisoformat(
                user_data["LastPlayedDate"].replace("Z", "+00:00")
            ).timestamp()
            path = item.get("Path") or item["Id"]
            for jellyfin_root, arr_root in (
                ("/media/movies", "/data/movies"),
                ("/media/tv", "/data/tv"),
            ):
                if path == jellyfin_root or path.startswith(jellyfin_root + "/"):
                    path = arr_root + path[len(jellyfin_root):]
                    break
            result.setdefault(path, {})[account["Id"]] = timestamp
    return result


def plan_deletions(watched, accounts, movies, episode_files, series, now):
    account_ids = {account["Id"] for account in accounts}
    plan = []
    for movie in movies:
        media_file = movie.get("movieFile")
        if not media_file:
            continue
        dates = watched.get(media_file["path"], {})
        if is_eligible(eligibility_record(dates, account_ids, now)):
            plan.append(("movie", media_file["id"], media_file["path"]))
    series_by_id = {item["id"]: item for item in series}
    grouped = {}
    for media_file in episode_files:
        grouped.setdefault(media_file["seriesId"], []).append(media_file)
    for series_id, files in grouped.items():
        show = series_by_id[series_id]
        seasons = {}
        for media_file in files:
            season = seasons.setdefault(
                media_file["seasonNumber"], {"episode_ids": set(), "requested": False}
            )
            season["episode_ids"].update(media_file.get("episodeIds", []))
        for show_season in show.get("seasons", []):
            seasons.setdefault(show_season["seasonNumber"], {
                "episode_ids": set(), "requested": False
            })["requested"] = bool(show_season.get("monitored"))
        full = {
            season["seasonNumber"] for season in show.get("seasons", [])
            if season.get("statistics", {}).get("episodeCount", 0) > 0
            and season.get("statistics", {}).get("episodeFileCount", 0)
            == season["statistics"]["episodeCount"]
        }
        removable = seasons_outside_buffer(seasons, full)
        for media_file in files:
            if media_file["seasonNumber"] not in removable:
                continue
            dates = watched.get(media_file["path"], {})
            if is_eligible(eligibility_record(dates, account_ids, now)):
                plan.append(("episode", media_file["id"], media_file["path"]))
    return plan


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--activate", action="store_true")
    parser.add_argument("--state", default="/var/lib/media-retention/state.json")
    parser.add_argument("--report", default="/var/lib/media-retention/report.json")
    parser.add_argument("--metrics", default="/var/lib/node_exporter/textfile_collector/media_retention.prom")
    parser.add_argument("--secrets", default="/etc/media/secrets.env")
    args = parser.parse_args()
    now = time.time()
    state = {"started_at": now, "active": False, "failures": 0, "deleted": 0}
    if os.path.exists(args.state):
        with open(args.state, encoding="utf-8") as source:
            state.update(json.load(source))
    if args.activate:
        state["active"] = True
    report_period_complete = now - state["started_at"] >= REPORT_DAYS * DAY
    mode = "active" if state["active"] and report_period_complete else "report"
    try:
        secrets = read_secrets(args.secrets)
        jellyfin = API("http://127.0.0.1:8096", secrets["JELLYFIN_API_KEY"])
        accounts = jellyfin.call("GET", "/Users")
        watched = gather_watches(jellyfin, accounts)
        radarr = API("http://127.0.0.1:7878/api/v3", secrets["RADARR_API_KEY"])
        sonarr = API("http://127.0.0.1:8989/api/v3", secrets["SONARR_API_KEY"])
        movies = radarr.call("GET", "/movie")
        episode_files = []
        series = sonarr.call("GET", "/series")
        for show in series:
            episode_files.extend(sonarr.call("GET", f"/episodefile?seriesId={show['id']}"))
        plan = plan_deletions(watched, accounts, movies, episode_files, series, now)
        atomic_json(args.report, {
            "generated_at": now, "mode": mode,
            "candidates": [
                {"kind": kind, "arr_id": item_id, "path": path}
                for kind, item_id, path in plan
            ],
        })
        if mode == "active":
            for kind, item_id, _ in plan:
                client = radarr if kind == "movie" else sonarr
                endpoint = "moviefile" if kind == "movie" else "episodefile"
                client.call("DELETE", f"/{endpoint}/{item_id}")
                state["deleted"] += 1
        state["last_success"] = now
    except Exception:
        state["failures"] += 1
        state["last_failure"] = now
        raise
    finally:
        atomic_json(args.state, state)
        publish_metrics(args.metrics, mode, state["failures"], state["deleted"],
                        state.get("last_success", 0),
                        state.get("last_failure", 0))


if __name__ == "__main__":
    main()
