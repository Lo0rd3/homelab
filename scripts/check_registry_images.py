#!/usr/bin/env python3
"""Check changed tracked image declarations. Registry requests are opt-in."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib import error, request as urllib_request
from urllib.parse import urlencode, urlsplit

import yaml


class CheckError(Exception):
    pass


ACCEPT = ", ".join((
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
))


def http_json(url, headers):
    try:
        with urllib_request.urlopen(
            urllib_request.Request(url, headers=headers), timeout=30
        ) as response:
            return response.status, dict(response.headers), json.load(response)
    except error.HTTPError as exc:
        return exc.code, dict(exc.headers), {}
    except (OSError, ValueError):
        raise CheckError("Registry unavailable or invalid JSON. Retry and check registry status.") from None


def image_parts(image):
    if not re.fullmatch(r"[a-z0-9][a-z0-9./:_@-]*", image, re.IGNORECASE):
        raise CheckError("Invalid image pin. Use a literal registry/repository:tag.")
    if "@" in image:
        name, separator, reference = image.partition("@")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", reference):
            raise CheckError("Invalid image digest. Use sha256 with 64 hexadecimal digits.")
        if ":" in name.rsplit("/", 1)[-1]:
            name = name.rsplit(":", 1)[0]
    else:
        name, separator, reference = image.rpartition(":")
    if not separator or "/" in reference:
        raise CheckError(f"{image}: explicit tag required.")
    parts = name.split("/")
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        host, repository = parts[0], "/".join(parts[1:])
    else:
        host, repository = "registry-1.docker.io", name if "/" in name else f"library/{name}"
    if host == "docker.io":
        host = "registry-1.docker.io"
    return host, repository, reference


def check_image(image, request=http_json, platform="linux/amd64"):
    host, repository, reference = image_parts(image)
    headers = {"Accept": ACCEPT}

    def digest(value):
        if not isinstance(value, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
            raise CheckError(f"{image}: invalid manifest digest. Check registry metadata.")
        return value

    def validate_manifest(value):
        if not isinstance(value, dict) or value.get("schemaVersion") != 2:
            raise CheckError(f"{image}: invalid manifest. Expected OCI or Docker schema 2 metadata.")
        if "manifests" in value:
            items = value["manifests"]
            if not isinstance(items, list) or any(
                not isinstance(item, dict) or not isinstance(item.get("platform", {}), dict)
                for item in items
            ):
                raise CheckError(f"{image}: invalid manifest index. Check registry metadata.")
        elif not isinstance(value.get("config"), dict):
            raise CheckError(f"{image}: invalid manifest config. Check registry metadata.")
        return value

    def get(path):
        url = f"https://{host}/v2/{repository}/{path}"
        status, response_headers, body = request(url, headers.copy())
        challenge = next((value for key, value in response_headers.items()
                          if key.lower() == "www-authenticate"), "")
        if status == 401 and challenge.lower().startswith("bearer ") and "Authorization" not in headers:
            fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
            realm = urlsplit(fields.get("realm", ""))
            if realm.scheme != "https" or not realm.hostname or realm.username or realm.password:
                raise CheckError(f"{image}: authentication failed. Registry requires a valid HTTPS token endpoint.")
            query = urlencode({
                "service": fields.get("service", host),
                "scope": f"repository:{repository}:pull",
            })
            token_status, _, token_body = request(
                realm.geturl() + ("&" if realm.query else "?") + query,
                {"Accept": "application/json"},
            )
            token = token_body.get("token", token_body.get("access_token"))
            if token_status == 200 and isinstance(token, str) and token:
                headers["Authorization"] = f"Bearer {token}"
                status, _, body = request(url, headers.copy())
            else:
                if token_status == 404:
                    raise CheckError(f"{image}: authentication endpoint unavailable. Check registry token service status.")
                status = token_status if token_status != 200 else 401
        if status != 200:
            messages = {
                404: "manifest not found. Check the exact tag or version prefix",
                401: "authentication failed. Check anonymous pull access or registry authentication policy",
                403: "access denied. Check registry pull permissions",
                429: "rate limited. Retry after the registry limit resets",
            }
            message = messages.get(status, "registry unavailable. Retry and check registry status")
            raise CheckError(f"{image}: {message} (HTTP {status}).")
        return body

    os_name, architecture = platform.split("/")
    manifest = validate_manifest(get(f"manifests/{reference}"))
    if "manifests" in manifest:
        matches = [
            item for item in manifest["manifests"]
            if item.get("platform", {}).get("os") == os_name
            and item.get("platform", {}).get("architecture") == architecture
        ]
        if not matches:
            raise CheckError(f"{image}: deployment platform {platform} unavailable.")
        manifest = validate_manifest(get(f"manifests/{digest(matches[0].get('digest'))}"))
    config_descriptor = manifest.get("config", {})
    config = get(f"blobs/{digest(config_descriptor.get('digest'))}")
    if (config.get("os"), config.get("architecture")) != (os_name, architecture):
        raise CheckError(f"{image}: deployment platform {platform} unavailable.")


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], text=True, stderr=subprocess.DEVNULL
    )


def scalar_variables(value):
    variables = {}
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and isinstance(item, (str, int, float)):
                variables.setdefault(key, set()).add(str(item))
            for name, choices in scalar_variables(item).items():
                variables.setdefault(name, set()).update(choices)
    elif isinstance(value, list):
        for item in value:
            for name, choices in scalar_variables(item).items():
                variables.setdefault(name, set()).update(choices)
    return variables


def image_declarations(value, location=(), inherited=None, variables=None):
    images = {}
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and (key == "image" or key.endswith("_image")):
                if isinstance(item, str):
                    tag = value.get(key + "_tag")
                    tags = (variables or {}).get(key + "_tag", ())
                    if tag is None and tags and "@" not in item and ":" not in item.rsplit("/", 1)[-1]:
                        for inherited_tag in tags:
                            images[location + (key, inherited_tag)] = f"{item}:{inherited_tag}"
                    else:
                        images[location + (key,)] = f"{item}:{tag}" if tag is not None else item
            if isinstance(key, str) and key.endswith("_image_tag") and key[:-4] not in value:
                for name in (inherited or {}).get(key[:-4], ()):
                    images[location + (key, name)] = f"{name}:{item}"
            images.update(image_declarations(item, location + (key,), inherited, variables))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            images.update(image_declarations(item, location + (index,), inherited, variables))
    return images


def pins_at(repo, revision):
    pins = {}
    documents = []
    templates = []
    paths = git(repo, "ls-tree", "-r", "--name-only", revision, "--", "ansible").splitlines()
    for path in paths:
        if not path.endswith((".yml", ".yaml", ".j2")) or "/tests/" in path:
            continue
        text = git(repo, "show", f"{revision}:{path}")
        if path.endswith(".j2"):
            for number, line in enumerate(text.splitlines()):
                match = re.match(r'\s*(?:image:\s*|[A-Z_]*IMAGE=)(.*)', line)
                if not match:
                    continue
                value = match[1].strip()
                value = value.strip("'\"")
                templates.append((path, number, value))
            continue
        for number, document in enumerate(yaml.safe_load_all(text)):
            documents.append((path, number, document))
    inherited = {}
    variables = {}
    for _, _, document in documents:
        for name, choices in scalar_variables(document).items():
            variables.setdefault(name, set()).update(choices)
        for location, image in image_declarations(document).items():
            key = location[-1]
            if isinstance(key, str) and key.endswith("_image"):
                name = image.split("@")[0]
                if ":" in name.rsplit("/", 1)[-1]:
                    name = name.rsplit(":", 1)[0]
                inherited.setdefault(key, set()).add(name)
    for path, number, document in documents:
        pins.update(image_declarations(document, (path, number), inherited, variables))
    for path, number, value in templates:
        choices = {value}
        for expression, name, fallback in re.findall(
            r"""({{\s*(\w+)\s*(?:\|\s*default\(['"]([^'"]+)['"]\)\s*)?}})""",
            value,
        ):
            replacements = variables.get(name, set()) | ({fallback} if fallback else set())
            choices = {
                choice.replace(expression, replacement)
                for choice in choices for replacement in replacements
            }
        if not choices or any("{{" in choice or "${" in choice for choice in choices):
            pins[(path, number)] = ("unresolved", value)
        else:
            pins[(path, number)] = ("pins", tuple(sorted(choices)), value)
    return pins


def changed_pins(repo, base, head):
    before = pins_at(repo, base)
    after = pins_at(repo, head)
    changed = set()
    for location, pin in after.items():
        if before.get(location) == pin:
            continue
        if isinstance(pin, tuple):
            if pin[0] == "unresolved":
                raise CheckError(
                    f"Cannot resolve changed image declaration at {location[0]}:{location[1] + 1}. "
                    "Use a literal pin or tracked scalar image variables."
                )
            changed.update(pin[1])
        else:
            changed.add(pin)
    return sorted(changed)


def main(argv=None, request=http_json):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--list", action="store_true", help="List changes offline.")
    modes.add_argument("--verify", action="store_true", help="Contact registries to verify changed pins.")
    parser.add_argument("--platform", default="linux/amd64", choices=("linux/amd64",),
                        help="Deployment platform. Current Guests use linux/amd64.")
    args = parser.parse_args(argv)
    if not args.list and not args.verify:
        print("Choose --list for offline discovery or --verify for registry requests.", file=sys.stderr)
        return 2
    try:
        pins = changed_pins(args.repo, args.base, args.head)
        failed = False
        for pin in pins:
            if args.list:
                print(pin)
                continue
            try:
                check_image(pin, request=request, platform=args.platform)
                print(f"{pin}: manifest available for {args.platform}.")
            except CheckError as exc:
                print(str(exc), file=sys.stderr)
                failed = True
        return 1 if failed else 0
    except CheckError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (subprocess.CalledProcessError, yaml.YAMLError):
        print("Image check failed. Check tracked YAML and available Git revisions.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
