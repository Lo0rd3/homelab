# Technology recommendations

Research date: 2026-12-02

This report compares official guidance with the repository patterns visible on
the research date. Recommendations are scoped to this Proxmox homelab, not to
large clustered deployments. Official documentation changes over time. Check
the cited version-specific guidance before adopting a version-sensitive setting.

## Backup credential handling

`homelab-backup-secrets.yml` exists locally as an ignored, untracked file with
mode `0600`. The current Git history has no entry for that path. The file name
and runbooks indicate that it holds backup variables, but its values have not
been reproduced or assessed here. This does not establish that credentials
were committed or exposed. Keep the file outside Git and review it locally.
Rotate credentials only if they were shared, committed, or otherwise exposed.
Do not copy secret values into this report or a replacement file.

Ansible Vault can encrypt sensitive variables and files in source control, but
its encryption protects data at rest only. Decrypted values still need careful
handling in tasks and logs. See the [Ansible Vault guide](https://docs.ansible.com/projects/ansible/latest/vault_guide/vault.html).
For this repository, an external secret store or protected operator-side file
fits the existing “external variables or host-side secret files” rule. If a
secret must enter an Ansible task, keep `no_log: true` on secret-bearing tasks.

Terraform's `sensitive` marking redacts values from CLI output but does not
remove them from state or plan files. Terraform 1.10 and later support
ephemeral values, and 1.11 and later support provider write-only resource
arguments where available. Check the `bpg/proxmox` provider schema before
relying on those features. See [Terraform sensitive data](https://developer.hashicorp.com/terraform/language/manage-sensitive-data).

## Terraform

**Already handled:** the environment pins Terraform to `~> 1.15.0` and the
`bpg/proxmox` provider to `~> 0.96.0`. CI runs recursive formatting, backend
less initialization, and validation. The repository excludes state and plans
from Git.

**Repository gaps and recommendations:**

- Keep `terraform/environments/homelab/.terraform.lock.hcl` tracked and keep CI
  initialization on the same lock file. The lock file records selected provider
  versions and checksums, so local and CI installs use the same provider build. See
  [Terraform dependency lock file](https://developer.hashicorp.com/terraform/language/files/dependency-lock).
- Keep state access narrow and encrypted. The current safety guide identifies
  state and plans as sensitive but does not describe a protected shared state
  backend. For a single operator, a local state file can be a deliberate
  tradeoff if it has protected storage and an independent backup. Document who
  can access it and how it can be recovered. HashiCorp recommends remote
  storage, encryption at rest, access controls, and audit logs where those
  controls are available. See [state security best practices](https://developer.hashicorp.com/terraform/language/manage-sensitive-data#state-security-best-practices).
- CI's `terraform init -backend=false` and `terraform validate` check
  configuration without connecting to Proxmox. Preserve that boundary. Plans
  and applies are live operations under the repository safety instructions.
- Keep provider credentials out of configuration and source control. Add
  `sensitive = true` to secret input variables to redact normal CLI output, but
  do not treat that marking as state encryption.

## Ansible

**Already handled:** `ansible/requirements.yml` pins the `ansible.posix` and
`community.docker` collection versions. CI installs those pinned collections,
checks inventory and all playbook syntax, and runs repository tests. The backup
role validates external secret inputs, applies `no_log` to secret tasks, uses
root-owned secret paths with mode `0600`, and pins SSH host keys.

**Repository gaps and recommendations:**

- Pin `ansible-core` to a supported tested version in CI and document the
  supported controller version. CI currently installs the unconstrained
  `ansible-core` package, so the tested runtime can change without a repository
  change. Align the pin with the role minimums and collection compatibility.
- Keep using fully qualified module names, explicit collection pins, and
  syntax checks. The official Ansible documentation recommends FQCNs and
  supports pinning collections with a `requirements.yml` file. See
  [collections in playbooks](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_reuse.html#using-collections)
  and [installing collections](https://docs.ansible.com/projects/ansible/latest/collections_guide/collections_installing.html).
- Do not add a real unencrypted secrets file to the repository. Ansible Vault
  is an option if encrypted secrets need version control; keep its password
  separate from the encrypted content. Remember that Vault does not protect
  decrypted values at runtime.
- Review privilege escalation and SSH trust when adding hosts. The backup
  orchestration role already has explicit host-key pins and a restricted source
  account, which are useful patterns to keep.

## Docker Compose

**Already handled:** services run in Compose inside selected VMs. The repo uses
restart policies, read-only secret mounts in monitoring, health checks in some
media services, and pinned image tags in several service defaults. Runbooks
include `docker compose config` checks and service health procedures.

**Repository gaps and recommendations:**

- Prefer immutable image digests for services where reproducible rollback and
  controlled updates matter. A version tag is better than `latest`, but a tag
  can still be republished. Consider recording the digest alongside human
  readable version information and updating it through a deliberate change.
  Compose accepts image references and Docker documents image pinning in its
  [build best practices](https://docs.docker.com/build/building/best-practices/).
- Audit Compose templates for service ports that bind to all host interfaces.
  Publish only the ports needed on the LAN, and use an explicit host address
  where local-only access is intended. This matters for Prometheus and
  administration endpoints in particular.
- Use Compose secrets for service credentials when the service supports
  reading a secret file. Compose mounts declared secrets as files and grants
  access per service. This does not replace host filesystem permissions or
  protect secrets from host root. See [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/).
- Continue validating rendered Compose configuration before deployment.
  Docker documents `docker compose config` as the command that renders and
  validates the effective Compose model. Do not treat successful rendering as
  a live health check. See [docker compose config](https://docs.docker.com/reference/cli/docker/compose/config/).
- Existing `cap_drop` and read-only mounts are good controls. Where compatible,
  add `read_only: true`, a non-root user, and only the capabilities and devices
  the workload needs. Test hardware-accelerated media services carefully
  because device access can require exceptions.

## Proxmox VE

**Already handled:** the repository splits guest creation into Terraform and
host-only steps into explicit Ansible roles and playbooks. Its runbooks cover
media storage, GPU passthrough, recovery, and backup operation. This matches
the platform's VM and LXC model.

**Repository gaps and recommendations:**

- Keep Proxmox management credentials scoped to the required API permissions.
  Proxmox supports role-based permissions on specific objects. Prefer
  dedicated automation identities and narrow roles over using an administrator
  identity in automation. See the
  [Proxmox VE Administration Guide, user management](https://pve.proxmox.com/pve-docs/pve-admin-guide.html#chapter_user_management).
- Keep the Proxmox management interface and API on a trusted management
  network. Use the integrated firewall and network segmentation to limit which
  clients reach the host. See the
  [Proxmox VE Administration Guide, firewall](https://pve.proxmox.com/pve-docs/pve-admin-guide.html#chapter_pve_firewall).
- Treat LXC as a different isolation boundary from a VM. Keep containers
  unprivileged unless a documented requirement forces an exception, and
  document that exception in the relevant runbook. The Proxmox guide describes
  unprivileged containers and their user namespace mapping in
  [container security](https://pve.proxmox.com/pve-docs/pve-admin-guide.html#pct_container_security).
- Proxmox guest backup and Restic service-data backup cover different recovery
  needs. Preserve both where needed and document which one restores a full
  guest versus service data.

## Backup, security, and monitoring

**Already handled:** the repository has central Restic backups to B2, separated
per-service repositories, defined retention, host-key pinning for source
collection, service-specific restore procedures, and monitoring for
infrastructure and service state. Monitoring administrative endpoints are
intended to bind to localhost. Prometheus retention has both time and size
limits.

**Repository gaps and recommendations:**

- Make repository integrity checks and restore tests scheduled operator
  procedures with recorded dates and outcomes. Run `restic check` regularly.
  The Restic documentation distinguishes structural checks from full data
  reads, which take more time and bandwidth. Rotate `--read-data` or
  `--read-data-subset` checks to cover backup content. A backup job succeeding
  does not prove a restore works. See
  [Restic repository checks](https://restic.readthedocs.io/en/stable/045_working_with_repos.html#checking-integrity-and-consistency).
- Keep backup credentials separate from backup data, restrict their permissions,
  and test access after rotation. Restic encrypts repository contents, but
  losing the repository password can make the backup unrecoverable. See
  [Restic encryption](https://restic.readthedocs.io/en/stable/030_preparing_a_new_repo.html).
- Ensure B2 credentials grant only the needed bucket access and keep the
  ability to delete or alter historical backups separate where the provider
  supports it. An offsite backup is less useful if the same compromised
  identity can delete both live data and all recovery points.
- Keep Prometheus and exporter endpoints off public networks. Prometheus says
  its HTTP endpoints expose monitored data and administrative or debugging
  information and should not be exposed publicly without appropriate controls.
  The existing localhost rule in `AGENTS.md` aligns with this guidance. See
  [Prometheus security model](https://prometheus.io/docs/operating/security/).
- Close the monitoring alerting gap documented in the runbook. Alertmanager
  currently has a local receiver that does not deliver notifications. Pick an
  operator-owned delivery path or state clearly that alerts are dashboard-only.
  Prometheus advises monitoring components for failure and restarting them
  automatically; it also notes that Alertmanager's API permits alert and
  silence changes to anyone who can reach it without authentication.
- Pin and periodically review monitoring container versions. Current tags are
  pinned, but the repository should set a regular review cadence for security
  updates and compatible upgrades. Avoid changing running service versions
  without the relevant runbook and backup checks.

## Suggested updates to `AGENTS.md`

The repository adopted most of these rules after the research date. `AGENTS.md`
is the current source of truth. These items remain open:

1. Pin the Ansible controller version in CI as well as the collections.
2. Schedule Restic integrity checks and restore tests, and record the dates and
   outcomes in the backup runbooks.

## Official sources

- [Terraform sensitive data and state security](https://developer.hashicorp.com/terraform/language/manage-sensitive-data)
- [Terraform dependency lock file](https://developer.hashicorp.com/terraform/language/files/dependency-lock)
- [Ansible Vault](https://docs.ansible.com/projects/ansible/latest/vault_guide/vault.html)
- [Ansible collection installation](https://docs.ansible.com/projects/ansible/latest/collections_guide/collections_installing.html)
- [Docker Compose production guidance](https://docs.docker.com/compose/how-tos/production/)
- [Docker Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/)
- [Proxmox VE Administration Guide](https://pve.proxmox.com/pve-docs/pve-admin-guide.html)
- [Restic repository integrity checks](https://restic.readthedocs.io/en/stable/045_working_with_repos.html#checking-integrity-and-consistency)
- [Prometheus security model](https://prometheus.io/docs/operating/security/)
