# Platform operations

This is the simple day-to-day flow I want to follow for this repo.

## Main order

When I change infrastructure or services, I want to think in this order:

1. Terraform
2. Proxmox host steps if needed
3. Ansible
4. validation

That keeps the split clear and helps me avoid weird half-applied changes.

## 1. Terraform checks

### Supported offline validation command

After preparing the prerequisites below, run this command from the repository root:

```bash
HOMELAB_PYTHON=/path/to/venv/bin/python PROMTOOL=/path/to/promtool ./validate-offline.py
```

The command also works outside the repository when invoked by its absolute path.
It uses an already installed Python 3 interpreter to start. `HOMELAB_PYTHON`
selects the prepared Python 3.14 controller environment. Without that variable,
the command checks and uses the Python interpreter that started it, such as an
activated virtual environment. Use the actual installed interpreter path rather
than a version-manager shim that could install Python.

The command checks the exact packages in `ansible/requirements-controller.txt`,
the installed collection manifests against `ansible/requirements.yml`, initialized
Terraform local modules, and the exact promtool version in
`ansible/tests/fixtures/prometheus/version.txt`, currently 3.3.0. It then runs:

- Recursive Terraform formatting checks and environment validation.
- Ansible inventory parsing and syntax checks for every `playbooks/*.yml`.
- All repository unit tests with promtool required.

The command runs Ansible through the selected Python interpreter. It does not use
the proxy wrapper, source `.env`, load Terraform variable files, initialize a
backend, install packages, download collections, or run live playbooks.
It clears inherited credentials and command overrides and uses a temporary
home directory with an empty Terraform CLI configuration. It disables Terraform
update checks and restricts Ansible to repository-local collections.
The installed tools, provider binaries, and tracked configuration must be trusted.
This command is not an operating-system network sandbox.

Missing prerequisites and failed checks return a nonzero status and report
incomplete validation. The command stops at the first failure. Later checks
remain unrun. A passing result does not prove live Service health, credential
validity, backup success, or Restore validity. Trivy scans remain separate CI
checks and are not part of this local command.

### Prepare prerequisites separately

Preparation is not part of offline validation. Do not fetch missing prerequisites
while running the command:

1. Provide an installed Terraform executable on `PATH`. CI uses Terraform 1.15.0.
2. Prepare the Python 3.14 environment and pinned collection archives as described
   under "Prepare the controller environment" and "Install pinned collections"
   below.
3. Provide promtool 3.3.0 through the checksum-verified preparation procedure in
   `docs/runbooks/monitoring-01.md`. Set `PROMTOOL` to its executable path or put
   it on `PATH`. The complete command never permits an optional promtool skip.
4. Prepare Terraform modules and the locked provider binaries separately in
   `terraform/environments/homelab/.terraform`. Initialization must disable the
   backend with `terraform init -backend=false -input=false -lockfile=readonly`.
   Use approved provider artifacts and a filesystem mirror when preparing without
   registry access. Initialization can otherwise contact the registry, so do not
   run it under offline-validation approval. Do not supply real credentials or
   initialize a remote backend. Keep the existing provider lock file unchanged.

The command checks the local module manifest before validation. Terraform
validation diagnoses missing or incompatible provider binaries without running
initialization. Its failure blocks completion until preparation is corrected.
No Terraform plan, state access, or managed infrastructure access is required.

### Individual Terraform checks

From `terraform/environments/homelab`:

```bash
terraform fmt -check
terraform validate
```

Pull requests run these checks in GitHub Actions. CI also checks the Ansible
inventory and playbook syntax, then scans Terraform configuration and the
tracked Terraform and Ansible dependency declarations with Trivy. High and
critical Trivy findings fail the workflow. The scans do not initialize a
Terraform backend or read local state, secrets, temporary files, or restored
service data.

### Container image manifest checks

The separate `Changed container image manifests` CI job contacts public
registries. It compares the pull request base and head commits and checks changed
image declarations under `ansible/`. It checks literal Compose images, Ansible
`*_image` variables with optional `*_image_tag` values, and simple Jinja variable
references with optional literal `default()` values in Compose and environment
templates. Repository-only overrides use tracked tags of the matching image
variable. Tag-only overrides use tracked repositories. A repository that already
has a tag or digest keeps that pin unless its declaration has a sibling tag.

The checker checks each declared combination when variables have several tracked
values. It does not evaluate Ansible host or group precedence. It also checks
template defaults even when inventory overrides them. A template-only switch
between existing image variables checks the newly selected pins.

Changed template declarations that the checker cannot resolve fail before any
registry requests. The error names the file and line, not the expression.
This includes missing variables, unsupported filters, and Compose `${NAME}`
references. Keep pins in the supported forms rather than constructing release
names with arbitrary template expressions.

The checker requests OCI and Docker schema 2 manifests. For multi-platform
indexes, it fetches the `linux/amd64` child manifest. It also checks the image
config's OS and architecture. All current Docker Guests use `linux/amd64`.
Update the checker and CI platform policy if that changes.

A missing manifest fails with the image name and a tag-prefix check instruction.
Authentication failures, denied access, rate limits, registry outages, and
invalid metadata also fail CI with separate messages. Retry transient failures.
Check the registry's public pull policy for access failures. The checker uses
anonymous bearer authentication where required. It does not read Docker login
files, environment credentials, or GitHub secrets. Private registries need a
separately reviewed authentication change. Do not put credentials in image names.
Registry response bodies, tokens, and authentication headers are not printed.

Local offline validation does not run this job or request manifests. With
PyYAML already installed in the selected Python environment, inspect changed
pins without registry access:

```bash
python scripts/check_registry_images.py --base <fixed-base-commit> --list
```

Run the fixture tests through the existing offline repository test entrypoint:

```bash
cd ansible
python -m unittest discover -s tests -v
```

Neither command downloads dependencies. The checker reads committed Git trees,
not uncommitted changes or untracked files. Registry requests require the
separate `--verify` option and are not an offline check.

Manifest availability proves that registry metadata exists for the declared
platform at check time. It does not prove that layers can be pulled, that the
application is compatible with stored data, or that a Service works after an
update. Follow the Service runbook for approved live application verification.
This check does not complete the Media Service verification in issue #20.

If I am making real infra changes:

```bash
source ../../../.env
terraform plan
terraform apply
```

## 2. When Proxmox host steps are needed

Some things do not fit well in Terraform with the current token setup.

Example:
- LXC tunnel access
- dedicated `media` storage preparation
- Intel GPU isolation and PCI resource mapping

When that happens, I want to use the Proxmox host playbook or role at the point
documented in its runbook. Prepare dedicated storage before Terraform creates a
Guest disk on that storage.
Run `playbooks/proxmox-media-storage.yml` only for its documented destructive
storage-preparation procedure. Do not add it to `site.yml`.
Run `playbooks/proxmox-gpu-passthrough.yml` only through
`docs/runbooks/proxmox-gpu-passthrough.md`. The named PCI mapping must exist
before Terraform attaches it to `media-01`.

## 3. Ansible checks

### Prepare the controller environment

The supported controller is `ansible-core==2.21.5` on Python 3.14.
`ansible/requirements-controller.txt` is the shared dependency declaration for
CI and local validation. It also pins Jinja2 and PyYAML for the repository tests.
The controller satisfies the minimum Ansible versions declared by
`ansible.posix` 1.6.2 and `community.docker` 4.8.1.
`ansible/requirements.yml` also pins the `community.docker` dependency
`community.library_inventory_filtering_v1` to 1.1.5. Prepare its archive with the
other pinned collections. Controller and collection releases are separate.

Prepare a Python 3.14 virtual environment outside the repository. Provision its
packages through a separate approved artifact process. With the exact packages
and their transitive dependencies in a local wheel directory, install without
network access from the repository root:

```bash
/path/to/venv/bin/python -m pip install --no-index --find-links /path/to/wheels -r ansible/requirements-controller.txt
```

Activate that environment before the checks below. Missing packages or collection
artifacts block the affected checks; do not download replacements as part of
offline validation. CI provisions the same Python minor version and installs the
shared requirements before its existing pinned collection installation step.

The controller pin does not establish a successful GitHub Actions run. Record
the updated Ansible job's result after an approved workflow run. Local unit
tests and syntax checks do not prove live Service health or recoverability.

From `ansible/`:

### Install pinned collections without infrastructure contact

The non-builtin modules used by the tracked roles are pinned in
`requirements.yml` and installed into the repository-local
`.ansible/collections` path. For an offline-safe setup, first obtain the exact
collection archives through an approved, separate artifact process and make
them available to Ansible's local cache. Then install without contacting Galaxy:

```bash
ansible-galaxy collection install --offline -r requirements.yml -p .ansible/collections
```

Do not run this command until the approved collection artifacts are present: in
offline mode it must fail rather than fetch an unpinned or unreviewed release.
With the pinned collections already installed, syntax checks do not contact
managed hosts:

```bash
ansible-inventory --graph
ansible-playbook playbooks/site.yml --syntax-check
```

For service-specific work, I should syntax-check the specific playbook too.

Examples:

```bash
ansible-playbook playbooks/monitoring.yml --syntax-check
ansible-playbook playbooks/tailscale.yml --syntax-check
sh ./run-playbook.sh playbooks/proxy.yml --syntax-check
ansible-playbook playbooks/proxy-nginx.yml --syntax-check
ansible-playbook playbooks/adguard.yml --syntax-check
ansible-playbook playbooks/media.yml --syntax-check
ansible-playbook playbooks/media-applications.yml --syntax-check
ansible-playbook playbooks/proxmox-gpu-passthrough.yml --syntax-check
```

## 4. Apply Ansible

### Baseline host config

```bash
ansible-playbook playbooks/site.yml --limit '!proxy-01'
```

`site.yml` is not a complete rebuild entrypoint: it omits Vaultwarden and does
not provision the proxy TLS prerequisites. On a rebuild, do not include
`proxy-01` in this initial command: restore or issue its TLS material first,
then run the dedicated `proxy.yml` wrapper command. Run `vaultwarden.yml` and
the applicable service playbooks separately, following
`docs/runbooks/manual-recovery.md` when restoring state from B2.

### Service-specific runs

```bash
ansible-playbook playbooks/monitoring.yml --limit monitoring-01
ansible-playbook playbooks/tailscale.yml --limit prox,tailscale-01
sh ./run-playbook.sh playbooks/proxy.yml --limit proxy-01
ansible-playbook playbooks/vaultwarden.yml --limit vaultwarden-01
ansible-playbook playbooks/site.yml --limit adguard-01
ansible-playbook playbooks/backup.yml
ansible-playbook playbooks/media.yml --limit media-01
```

If a playbook needs a secret at runtime, I want to pass it in as an external var instead of storing it in Git.

For steady-state Media Service application updates, use
`playbooks/media-applications.yml --limit media-01` instead of `media.yml`
or `site.yml`. Follow the command approval procedure in
`docs/runbooks/media-01.md`. It requires approval for each host or Service
command, including read-only diagnostics. The focused entrypoint excludes
Guest baseline, kernel, reboot, retention, backup, and monitoring tasks.
DNS and proxy changes need separate scope and approval.

For steady-state Nginx changes with all required TLS and authentication files
already present, use `ansible-playbook playbooks/proxy-nginx.yml --limit proxy-01`
instead of `site.yml` or `proxy.yml`. This selects only the Nginx role without
ACME, baseline, node exporter, or backup export. It does not replace the full
proxy or Rebuild workflow. Follow the scope approval and validation procedure in
`docs/runbooks/proxy-01.md` before each command against a Guest or Service.

## 5. Secrets rule

I want to keep this simple:

- repo root `.env` for local provider-style values
- external Ansible vars for one-time secrets
- host-side secret files when the app expects them

I do not want to commit:
- passwords
- auth keys
- tokens
- real API credentials

For Prowlarr and Bazarr diagnostics, use
[credential-safe Service diagnostics](service-diagnostics.md). That workflow
reads protected credential files and prints only approved counts and boolean
states. Do not capture full application configuration or raw authenticated API
responses in terminal logs, agent sessions, or issue comments.

For the central backup playbook, provide the required untracked secret vars:

```bash
ansible-playbook playbooks/backup.yml -e @../homelab-backup-secrets.yml
```

## 6. Validation after changes

After I apply something, I want to check:

- the guest is reachable
- the service is up
- the right ports respond
- Prometheus sees the target if it should be monitored
- Grafana shows the service or host if it is part of monitoring

For `backup-01`, run the manual service and timer checks in
`docs/runbooks/backup-01.md`. A successful syntax check does not prove that B2
credentials, SSH trust, a Restic snapshot, or an AdGuard restore works.

For `proxy-01`, I also want to check:
- `nginx -t` passes on the guest
- `proxmox.idios`, `adguard.idios`, and `vault.idios` resolve to `192.168.1.3`
- each local hostname returns a response through the reverse proxy
- the local cert and key exist on `proxy-01` under `/etc/nginx/secrets/`
- `192.168.1.3:9100` is visible in Prometheus

## 7. Rebuild rule

If I need to rebuild something, I want to treat the repo as the source of truth
for infrastructure and tracked configuration, not as a complete recovery
entrypoint.

That means:
- Terraform recreates the guest
- Proxmox host automation handles host-only exceptions
- Ansible applies baseline and dedicated service playbooks

`site.yml` alone cannot rebuild the platform: it omits Vaultwarden and does not
create proxy TLS prerequisites. Restore service state and supply external
secrets with the dedicated playbooks and the canonical
`docs/runbooks/manual-recovery.md` procedure.

If I have to do too many manual fixes, I should write them down or automate them.

## 8. Quick troubleshooting

### Terraform

```bash
terraform validate
terraform plan
```

### Ansible

```bash
ansible-inventory --graph
ansible all -m ping
```

### Monitoring VM

```bash
ssh debian@monitoring-01
cd /opt/compose/monitoring
docker compose --env-file monitoring.env -f compose.yml ps
docker compose --env-file monitoring.env -f compose.yml logs --tail=100
```

Prometheus, Grafana, Alertmanager, node-exporter, and cAdvisor on
`monitoring-01` are administrative endpoints and bind only to `127.0.0.1`.
Review `docker compose --env-file monitoring.env -f compose.yml config` after
changes; do not expose them on the LAN without an approved reverse-proxy path.

### Tailscale router

```bash
ssh root@tailscale-01
tailscale status
```

### Reverse proxy

```bash
ssh debian@proxy-01
sudo nginx -t
curl -kI -H 'Host: proxmox.idios' https://127.0.0.1/
curl -kI -H 'Host: adguard.idios' https://127.0.0.1/
curl -kI -H 'Host: vault.idios' https://127.0.0.1/
curl -fsS http://127.0.0.1:9100/metrics >/dev/null
```

See `docs/runbooks/proxy-01.md` for the full proxy flow and the current iframe limitations.
See `docs/runbooks/backup-01.md` for central backup failure and restore flow.
See `docs/runbooks/vaultwarden-migration.md` for Vaultwarden Docker operation,
automated backup and Restic/B2 recovery for VM 101.
See `docs/runbooks/manual-recovery.md` for full-platform and B2 service recovery.

## 9. Small rule for future me

Before I change anything, I want to ask:

1. is this Terraform, Proxmox host, or Ansible?
2. what is the smallest safe order to apply it?
3. how will I verify it after?
