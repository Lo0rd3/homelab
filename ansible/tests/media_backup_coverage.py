"""Compare rendered Compose persistent mounts with the Service backup definition."""

from pathlib import PurePosixPath


def within(path, root):
    if path.startswith("volume:") or root.startswith("volume:"):
        return path == root
    return PurePosixPath(path).is_relative_to(PurePosixPath(root))


def mount_location(mount, project_name, project):
    if isinstance(mount, str):
        parts = mount.split(":")
        if len(parts) == 1:
            raise ValueError(f"{project_name}: anonymous volume {mount} needs a named source")
        source = parts[0]
        mount_type = "bind" if source.startswith(("/", ".")) else "volume"
    else:
        mount_type = mount["type"]
        if mount_type == "tmpfs":
            return None
        source = mount.get("source")
        if not source:
            raise ValueError(f"{project_name}: anonymous volume needs a named source")
    if mount_type == "volume":
        definition = (project.get("volumes") or {}).get(source) or {}
        name = definition.get("name", f"{project.get('name', project_name)}_{source}")
        return f"volume:{name}"
    if mount_type != "bind" or not source.startswith("/") or ".." in source.split("/"):
        raise ValueError(f"{project_name}: unsupported persistent mount {mount!r}")
    return str(PurePosixPath(source))


def check_coverage(projects, sources, exclusions):
    """Raise ValueError with application and location details for coverage gaps."""
    for path, reason in exclusions.items():
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"exclusion needs a reason: {path}")
    for source in sources:
        for path in source.get("exclude_paths", []):
            if not any(within(path, root) for root in exclusions):
                raise ValueError(f"exclusion needs a reason: {path}")
    for project_name, project in projects.items():
        for service_name, service in project.get("services", {}).items():
            for mount in service.get("volumes", []):
                location = mount_location(mount, project_name, project)
                if location is None:
                    continue
                if any(within(location, path) and reason for path, reason in exclusions.items()):
                    continue
                if any(
                    location == source["source_path"]
                    or (
                        source["mode"] == "directory"
                        and within(location, source["source_path"])
                    )
                    for source in sources
                ):
                    continue
                raise ValueError(
                    f"{project_name}/{service_name}: uncovered persistent location {location}"
                )
