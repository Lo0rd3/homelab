#!/usr/bin/env python3
"""Validate tracked configuration without preparing dependencies or contacting Guests."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parent
ANSIBLE = ROOT / "ansible"
TERRAFORM = ROOT / "terraform"
ENVIRONMENT = TERRAFORM / "environments/homelab"
PREPARATION = "See docs/runbooks/platform-operations.md for separate environment preparation."
PROBE = """
import importlib.metadata
import json
import sys
packages = {}
for name in sys.argv[1:]:
    try:
        packages[name] = importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        packages[name] = None
print(json.dumps({"python": list(sys.version_info[:2]), "packages": packages}))
"""


def fail(message):
    raise RuntimeError(f"{message}\n{PREPARATION}")


def executable(value, description):
    path = shutil.which(value)
    if not path:
        fail(f"Missing {description}: {value}. Provision it separately.")
    # Resolving a venv's Python symlink would select the base installation.
    return str(Path(path).absolute())


def run(command, cwd, environment, capture=False):
    print(f"Checking: {' '.join(map(str, command))}", flush=True)
    return subprocess.run(
        list(map(str, command)), cwd=cwd, env=environment,
        check=True, text=True, capture_output=capture,
    )


def validate():
    python = executable(os.environ.get("HOMELAB_PYTHON", sys.executable),
                        "controller Python. Set HOMELAB_PYTHON to a Python 3.14 environment")
    terraform = executable("terraform", "Terraform")
    promtool = executable(os.environ.get("PROMTOOL", "promtool"), "promtool")
    requirements = {}
    for line in (ANSIBLE / "requirements-controller.txt").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            name, version = line.split("==")
            requirements[name] = version
    playbooks = sorted((ANSIBLE / "playbooks").glob("*.yml"))
    if not playbooks:
        fail("No playbooks found in ansible/playbooks. Restore the tracked playbooks.")

    # Do not inherit provider credentials, CLI overrides, Python paths, Ansible
    # vault settings, or the user's home configuration.
    with tempfile.TemporaryDirectory(prefix="homelab-offline-") as directory:
        home = Path(directory)
        cli_config = home / "terraform.rc"
        cli_config.write_text("")
        environment = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(home),
            "LANG": "C.UTF-8",
            "PYTHONNOUSERSITE": "1",
            "CHECKPOINT_DISABLE": "1",
            "TF_IN_AUTOMATION": "1",
            "TF_INPUT": "0",
            "TF_CLI_CONFIG_FILE": str(cli_config),
            "TF_DATA_DIR": str(ENVIRONMENT / ".terraform"),
            "ANSIBLE_CONFIG": str(ANSIBLE / "ansible.cfg"),
            "ANSIBLE_COLLECTIONS_PATH": str(ANSIBLE / ".ansible/collections"),
            "ANSIBLE_COLLECTIONS_SCAN_SYS_PATH": "false",
            "REQUIRE_PROMTOOL": "1",
            "PROMTOOL": promtool,
        }
        probe = json.loads(run(
            [python, "-c", PROBE, *requirements], ROOT, environment, capture=True,
        ).stdout)
        if probe["python"] != [3, 14]:
            fail(f"Controller Python must be 3.14, found {probe['python']}. Set HOMELAB_PYTHON.")
        for name, version in requirements.items():
            actual = probe["packages"].get(name)
            if actual != version:
                fail(f"Controller environment requires {name}=={version}, found {actual!r}. "
                     "Install ansible/requirements-controller.txt from approved local artifacts.")
        collections = json.loads(run(
            [python, "-c",
             "import json, yaml; "
             "print(json.dumps(yaml.safe_load(open('requirements.yml'))['collections']))"],
            ANSIBLE, environment, capture=True,
        ).stdout)
        for collection in collections:
            namespace, name = collection["name"].split(".")
            manifest = (ANSIBLE / ".ansible/collections/ansible_collections" /
                        namespace / name / "MANIFEST.json")
            try:
                info = json.loads(manifest.read_text())["collection_info"]
                valid = (info["namespace"] == namespace and info["name"] == name
                         and info["version"] == str(collection["version"]))
            except (OSError, ValueError, KeyError):
                valid = False
            if not valid:
                fail(f"Missing or mismatched pinned collection {collection['name']} "
                     f"{collection['version']} at {manifest}. "
                     "Install approved collection archives separately with --offline.")
        modules = ENVIRONMENT / ".terraform/modules/modules.json"
        try:
            entries = json.loads(modules.read_text())["Modules"]
            initialized = bool(entries) and all(
                (ENVIRONMENT / entry["Dir"]).is_dir() for entry in entries
            )
        except (OSError, ValueError, KeyError):
            initialized = False
        if not initialized:
            fail(f"Terraform local modules are not initialized at {modules}. "
                 "Prepare modules and locked providers separately with the backend disabled. "
                 "This command never runs terraform init.")
        version = (ANSIBLE / "tests/fixtures/prometheus/version.txt").read_text().strip()
        result = run([promtool, "--version"], ROOT, environment, capture=True)
        if not re.search(rf"\bversion {re.escape(version)}(?:\s|,|$)",
                         result.stdout + result.stderr):
            fail(f"Expected promtool {version}. Provision the exact version separately.")

        run([terraform, "fmt", "-check", "-recursive"], TERRAFORM, environment)
        run([terraform, "validate", "-no-color"], ENVIRONMENT, environment)
        run([python, "-m", "ansible.cli.inventory", "--graph"], ANSIBLE, environment)
        for playbook in playbooks:
            run([python, "-m", "ansible.cli.playbook",
                 str(playbook.relative_to(ANSIBLE)), "--syntax-check"], ANSIBLE, environment)
        run([python, "-m", "unittest", "discover", "-s", "tests", "-v"], ANSIBLE, environment)
    print("Offline validation passed. Live Service health and restore validity were not checked.")


if __name__ == "__main__":
    try:
        validate()
    except (RuntimeError, OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Offline validation incomplete: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError):
            print(error.stdout or "", error.stderr or "", file=sys.stderr)
            print("Fix the failed check or provision its prerequisites separately. " + PREPARATION,
                  file=sys.stderr)
        sys.exit(1)
