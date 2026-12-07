# Monitoring-01

This is the main operations runbook for `monitoring-01`.

`monitoring-01` is the VM that runs the homelab monitoring stack.

The monitoring stack's administrative endpoints are published only on
`127.0.0.1`. Prometheus, Grafana, Alertmanager, node-exporter, and the local
cAdvisor must not be reachable on the LAN. Any future external access requires
an approved reverse-proxy path; do not widen the monitoring Compose port
bindings. The Media Service metrics are separate endpoints on `media-01`.

## 1. Current tracked state

I expect this host to be:
- VM hostname `monitoring-01`
- static address `192.168.1.87`
- reachable over Ansible as user `debian`
- Docker host for the monitoring stack
- running Prometheus, Grafana, Alertmanager, node-exporter, and cAdvisor

## 2. Truth sources

Use these files as the tracked source of truth:
- `terraform/environments/homelab/terraform.tfvars.example`
- `ansible/playbooks/monitoring.yml`
- `ansible/playbooks/site.yml`
- `ansible/inventories/homelab/hosts.yml`
- `ansible/inventories/homelab/host_vars/monitoring-01.yml`
- `ansible/inventories/homelab/group_vars/monitoring.yml`
- `ansible/roles/monitoring/defaults/main.yml`

## 3. Prerequisites and manual inputs

If I need to create or rotate the Grafana admin password, I must provide it as
an untracked external secret at runtime. Never commit credentials, private
keys, or password hashes.

If the secret file already exists on the host, I do not need to pass the password again.
The monitoring role keeps the file owned by root with mode `0640` and sets its
group to Grafana's container GID, `0`. The Grafana image runs as UID `472` and
GID `0`. The secrets directory is root-owned
with that group and mode `0750`, so Grafana can traverse the directory and read
the password without granting access to other users. Override
`monitoring_grafana_container_gid` if the configured Grafana image uses another
runtime GID.

## 4. Terraform checks

From `terraform/environments/homelab`:

```bash
terraform fmt -check
terraform validate
```

## 5. Provision or update the VM

```bash
source ../../../.env
terraform plan
terraform apply
```

I expect the VM to come up as `monitoring-01` at `192.168.1.87` and be
reachable by Ansible.

## 6. Ansible checks

From `ansible/`:

```bash
ansible-playbook playbooks/monitoring.yml --syntax-check
ansible-playbook playbooks/site.yml --syntax-check
```

### Offline Prometheus and ordering tests

Activate the supported Python controller environment described in
`platform-operations.md` before running repository tests. Use its Python, Jinja2,
and PyYAML dependencies rather than a separate monitoring test environment.

Promtool is a separate prerequisite. The required version is `3.3.0`, recorded
in `ansible/tests/fixtures/prometheus/version.txt`. It matches the tracked
Prometheus image version. Through a separate approved artifact process, obtain
the matching Prometheus release archive for the workstation architecture, verify
its release checksum, and extract `promtool` outside the repository. Set
`PROMTOOL` to that executable, or put it on `PATH`. Do not download or run a
container image as part of offline validation.

From `ansible/`, run the complete repository tests with promtool required:

```bash
PROMTOOL=/path/to/promtool REQUIRE_PROMTOOL=1 python -m unittest discover -s tests -v
```

CI provisions the pinned Linux amd64 release and verifies its published SHA256
checksum in a separate preparation step. CI sets `REQUIRE_PROMTOOL=1`, so a
missing executable fails rather than skips the monitoring checks. Local tests
without that flag report a skip when promtool is absent. A skipped check is
incomplete validation, not a pass. A wrong promtool version always fails.
Neither test mode downloads tools or contacts a Guest.

The tests render the tracked Prometheus templates with monitoring inventory
variables into a temporary directory. They relocate only the rule file mount
path and run `promtool check config`, `promtool check rules`, and fixture-based
`promtool test rules`. Fixtures cover successful, failed, equal, and missing
results, backup age, and disk alert thresholds and durations. Boolean comparison
results remain useful as dashboard gauges, but failure alert expressions must
filter successful results rather than return a zero-valued series.

Task-order tests check that restart notifications precede a synchronous handler
flush before runtime validation. They also check that Grafana can read its secret
and read and write its data directory before HTTP health checks. These are checks
of Tracked configuration. They do not prove a running deployment, live health,
backup integrity, or Restore validity. Issues #5 and #6 still require the approved
live drill and its resulting documentation.

## 7. Apply flow

If I need to create or rotate the Grafana admin password, I can pass it at runtime:

```bash
ansible-playbook playbooks/monitoring.yml --limit monitoring-01 \
  -e "monitoring_grafana_admin_password=replace-me-with-a-real-password"
```

If the secret file already exists and I am not changing it, I can run:

```bash
ansible-playbook playbooks/monitoring.yml --limit monitoring-01
```

## 8. Validation

### Check Docker Compose on the VM

```bash
ssh debian@monitoring-01
cd /opt/compose/monitoring
docker compose --env-file monitoring.env -f compose.yml config -q
docker compose --env-file monitoring.env -f compose.yml ps
docker compose --env-file monitoring.env -f compose.yml config
```

In the rendered configuration, each published port must begin with
`127.0.0.1:`. The final command is intentionally not quiet so the bindings can
be reviewed without starting or changing containers.

I expect these services to be running:
- `prometheus`
- `grafana`
- `alertmanager`
- `node-exporter`
- `cadvisor`

### Check local service endpoints on the VM

```bash
curl -fsS http://127.0.0.1:9090/-/healthy
curl -fsS http://127.0.0.1:3000/api/health
curl -fsS http://127.0.0.1:9093/-/healthy
curl -fsS http://127.0.0.1:9100/metrics >/dev/null
curl -fsS http://127.0.0.1:8080/healthz
```

Confirm these endpoints are not listening on `192.168.1.87` or any other LAN
address. cAdvisor runs without privileged mode or `/dev/kmsg`; its read-only
mounts and Docker socket are limited to the host data needed for container
metrics.

### Access Grafana from an operator workstation

Grafana listens on the VM's loopback address, so use an SSH tunnel instead of
opening port `3000` on the LAN:

```bash
ssh -N -L 3000:127.0.0.1:3000 debian@192.168.1.87
```

Keep the SSH session open and browse to `http://localhost:3000`. Sign in as
`admin` with the password stored on `monitoring-01` at
`/etc/monitoring/secrets/grafana_admin_password`. If local port `3000` is
already in use, forward local port `3001` instead:

```bash
ssh -N -L 3001:127.0.0.1:3000 debian@192.168.1.87
```

Then browse to `http://localhost:3001`.

### Check Prometheus and Grafana

In Prometheus:
- check that the managed homelab targets I expect today are up
- check that rules are loaded
- check that the Proxmox node (`192.168.1.1:9100`) and AdGuard guest
  (`192.168.1.252:9100`) are intentional `node_exporter` targets
- check that `backup-01` (`192.168.1.4:9100`) is up under the `node_exporter`
  job
- check that `monitoring-01` (`192.168.1.87:9100`) is up under the
  `node_exporter` job
- query `homelab_backup_last_success_timestamp_seconds` and
  `homelab_backup_last_failure_timestamp_seconds` to confirm that backup status
  metrics carry a `target` label
- check that Media Service container metrics are up at
  `192.168.1.6:8080` under the `cadvisor` job

The tracked extra `node_exporter` targets are backup-01
(`192.168.1.4:9100`), Proxmox (`192.168.1.1:9100`), tailscale-01
(`192.168.1.2:9100`), proxy-01 (`192.168.1.3:9100`), vaultwarden-01
(`192.168.1.5:9100`), media-01 (`192.168.1.6:9100`), the managed replacement
(`192.168.1.251:9100`), and AdGuard (`192.168.1.252:9100`). The replacement
remains expected-down until it is provisioned. The obsolete
`192.168.1.51:9100` address is not a target.

The tracked cAdvisor targets are monitoring-01 through the Compose service at
`cadvisor:8080` and media-01 at `192.168.1.6:8080`. Media-01 publishes
node-exporter and cAdvisor only on their documented metric ports. Do not route
these endpoints outside the homelab LAN.

### Validate rendered Prometheus configuration and rules

After applying the monitoring playbook, validate the rendered configuration on
`monitoring-01`. `promtool` is available in the Prometheus container, so this
does not require installing another package on the VM:

```bash
ssh debian@monitoring-01 \
  'docker compose --env-file /opt/compose/monitoring/monitoring.env \
  -f /opt/compose/monitoring/compose.yml exec -T prometheus \
  promtool check config /etc/prometheus/prometheus.yml'
```

I also check that Prometheus accepted the active configuration:

```bash
ssh debian@monitoring-01 'curl -fsS http://127.0.0.1:9090/-/healthy'
```

### Backup status alert contract

`backup-01` exposes its root-owned textfile metric through node_exporter. The
orchestrator atomically replaces the file after every target result while
retaining current success and failure series for every `target=<target-name>`:

- `homelab_backup_last_success_timestamp_seconds` records a successful snapshot.
- `homelab_backup_last_failure_timestamp_seconds` records a failed run.

`monitoring_backup_targets` declares every configured backup target. Do not rely
on backup alerts until the rendered rules pass `promtool` validation. Check the
textfile metrics and backup service manually until that check succeeds.

The metric file, Prometheus configuration, and alert annotations must never
contain B2 credentials, Restic passwords, SSH private keys, or service backup data.

### Media Service dashboard and local alerts

The `Media Service` dashboard shows the node and cAdvisor scrape health,
container count, `/srv/media` capacity, backup result, and retention result.
The media disk gauge changes to warning at 75 percent and critical at 90
percent. Matching Prometheus alerts remain visible in Grafana and Prometheus.
Alertmanager uses an empty `grafana-local` receiver and does not deliver
notifications by phone, email, webhook, or push.

The Media Service backup view consumes the existing backup timestamp metrics
with `target="media-01"`. It displays `Awaiting backup metric` until the backup
orchestrator exposes both series for that target. A reported failure activates
`MediaBackupFailed`; an absent metric does not.

Issue #16 will write these node-exporter textfile collector gauges:

- `homelab_media_retention_last_success_timestamp_seconds`
- `homelab_media_retention_last_failure_timestamp_seconds`

The retention producer must expose both gauges, set their values to Unix
timestamps, and replace its textfile atomically. Prometheus records
`homelab_media_retention_failure_state` as `1` when the failure timestamp is
newer than the success timestamp. The dashboard displays
`Awaiting retention metric` before the producer exists. A reported failure
activates `MediaRetentionFailed`; an absent metric does not.

In Grafana:
- log in with the configured admin user
- confirm the Prometheus datasource is there
- confirm the `Monitoring Overview` and `Media Service` dashboards are visible

### Check secret and config files

```bash
sudo ls -l /etc/monitoring/secrets/grafana_admin_password
sudo stat -c '%U:%G %a %n' /etc/monitoring/secrets/grafana_admin_password
docker compose --env-file monitoring.env -f compose.yml exec grafana \
  sh -c 'test -r /etc/monitoring/secrets/grafana_admin_password'
docker compose --env-file monitoring.env -f compose.yml exec grafana \
  sh -c 'test -r /var/lib/grafana && test -w /var/lib/grafana'
docker compose --env-file monitoring.env -f compose.yml exec grafana \
  sh -c 'find /var/lib/grafana -maxdepth 2 -type f -print'
ls -l /opt/monitoring/config/prometheus
ls -l /opt/monitoring/config/alertmanager
ls -l /opt/monitoring/config/grafana/provisioning
```

The password file must be owned by `root:0` with mode `640`. The Grafana
container must pass the read check for the mounted password and its data
directory. For an existing deployment, confirm the expected dashboards and
datasource load in Grafana after the health endpoint returns HTTP 200. A fresh
deployment requires a separate apply and health check; a syntax check does not
prove it works. Do not claim fresh deployment or existing data acceptance until
these checks pass on `monitoring-01`.

## 9. Backup and restore scope

`backup-01` stores only the required Grafana password file:

- `/etc/monitoring/secrets/grafana_admin_password` → `grafana_admin_password`
- Restic prefix: `homelab/monitoring-01`

Prometheus, Grafana, and Alertmanager application data are explicitly excluded.
Their live data directories must not be copied until a consistent snapshot or
quiesce design exists.

After a backup has run, validate and restore only to a protected temporary
directory on `backup-01`:

```bash
ssh debian@backup-01
sudo -i
read -rsp 'B2 account ID: ' B2_ACCOUNT_ID; echo
read -rsp 'B2 account key: ' B2_ACCOUNT_KEY; echo
read -rsp 'B2 bucket: ' B2_BUCKET; echo
export B2_ACCOUNT_ID B2_ACCOUNT_KEY B2_BUCKET
export RESTIC_PASSWORD_FILE=/etc/homelab-backup/secrets/restic-password
repo="b2:${B2_BUCKET}:homelab/monitoring-01"
restore_dir=$(mktemp -d /root/restore-monitoring-01.XXXXXX)
restic -r "$repo" snapshots --tag monitoring-01
restic -r "$repo" restore <snapshot-id> --target "$restore_dir"
manifest=$(find "$restore_dir" -type f -name manifest -print -quit)
test -n "$manifest"
payload=$(dirname "$manifest")
(cd "$payload" && sha256sum -c --strict checksums.sha256)
grafana_password=$(find "$restore_dir" -type f -name grafana_admin_password -print -quit)
test -n "$grafana_password"
```

Obtain credentials from the approved external secret source; do not source
`backup-runtime.conf`, which the runner parses as data. Restic preserves the
original staging path below `"$restore_dir"`, so use `"$grafana_password"`
rather than an assumed path. Compare the restored file before installing it as
root at `/etc/monitoring/secrets/grafana_admin_password`; do not put the value
in Git or logs. The tracked repository does not attest to a completed backup or
restore; record any live validation in the operator-managed backup inventory.

## 10. Recovery

If a service is down:

```bash
cd /opt/compose/monitoring
docker compose --env-file monitoring.env -f compose.yml ps
docker compose --env-file monitoring.env -f compose.yml logs --tail=100
```

If Grafana auth is wrong:
- check `/etc/monitoring/secrets/grafana_admin_password`
- rerun the playbook with a new `monitoring_grafana_admin_password`

If monitoring targets are missing:
- check Prometheus target status
- check local service health endpoints
- check whether node exporter or cAdvisor is still running

## 11. Related docs

- `docs/runbooks/platform-operations.md` for repo-wide apply order
- `docs/runbooks/manual-recovery.md` for full-platform or service recovery
- `ansible/README.md` for playbook entrypoints
