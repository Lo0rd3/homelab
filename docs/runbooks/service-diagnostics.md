# Credential-safe Service diagnostics

Use `ansible/tools/service_diagnostics.py` for the supported Prowlarr and
Bazarr configuration summaries. Do not print full application configuration,
raw API responses, authentication headers, cookies, or credential-bearing URLs
into a terminal recording, agent session, or issue comment. Removing fields
with known secret names is not sufficient. New response fields can contain
credentials.

## Approval and scope

Every diagnostic invocation contacts the Media Service through the private
HTTPS proxy. Obtain approval for each command before execution, including
read-only requests. State the target Service, endpoint, exact command, and
expected output. These GET requests do not change application configuration or
restart applications. They disclose the API key only to the approved HTTPS
endpoint and can create access-log entries there.

Use a trusted Linux operator workstation with private DNS, an approved LAN or
Tailscale route, and the local certificate authority installed. Do not disable
TLS verification or expand firewall access to make diagnostics work.
Approval for this workflow does not authorize SSH, deployment, rotation, or
additional API requests.

## Protected credential files

Provision one file per application through the approved external secret-file
process. Use the application's API key, not a login password or subtitle
provider credential. Keep these files outside the repository in a directory
owned by the operator with mode `0700`. Each file must:

- Be a regular file owned by the account that runs the command.
- Have mode `0600` or `0400`, no additional hard links, and no symlink.
- Contain only the 32-character hexadecimal API key, with an optional final
  newline.

The command checks the opened file's metadata before reading its contents.
It rejects missing files, non-files, insecure permissions, and invalid key
contents before making a request. It does not read `.env`, application
configuration files, browser cookies, or password-manager environment values.

Do not pass a key as an argument, interpolate it into a URL, use command
substitution, export it into the environment, or paste it into a shell
assignment or here-document. Disable shell tracing before credential
provisioning. Do not provision secrets through an agent session or a recorded
terminal. The diagnostic command passes only the credential file path on its
command line. It reads the key inside Python and sends it in the `X-Api-Key`
header without a subprocess.

## Supported commands and output allowlists

After separate approval for each invocation, run from the repository root:

```bash
python3 ansible/tools/service_diagnostics.py prowlarr \
  --credential-file "$HOME/.local/share/homelab-diagnostics/prowlarr.key"
python3 ansible/tools/service_diagnostics.py bazarr \
  --credential-file "$HOME/.local/share/homelab-diagnostics/bazarr.key"
```

| Profile | Fixed GET endpoint | Complete stdout field allowlist |
| --- | --- | --- |
| `prowlarr` | `https://prowlarr.idios/api/v1/indexer` | `service`, `indexers_total`, `indexers_enabled` |
| `bazarr` | `https://bazarr.idios/api/system/settings` | `service`, `sonarr_enabled`, `radarr_enabled`, `providers_enabled` |

`service` is a fixed profile name, not response text. Counts are integers
derived from lists. Integration states accept only JSON booleans. The
Prowlarr profile counts indexers and their `enable` values. The Bazarr profile
reads `general.use_sonarr`, `general.use_radarr`, and the length of
`general.enabled_providers`. It never copies free-text response values into
output. Indexer names, provider names, versions, URLs, paths, and arbitrary
fields are outside the allowlist. Adding fields requires a code change and
offline disclosure tests.

The command does not offer a raw-output, debug, custom-URL, or insecure-TLS
option. It rejects redirects and ignores environment HTTP proxies. It does
not load a cookie jar. A request has a 10-second socket timeout and a 1 MiB
response limit. The response remains in process memory and is not written to
disk.

## Failure handling

Success returns exit status `0` and one JSON object on stdout. Failure leaves
stdout empty and prints one fixed message on stderr:

| Message suffix | Exit status | Operator action |
| --- | --- | --- |
| `invalid_arguments` | `2` | Check `--help` and the supported command syntax. |
| `credential_file` | `1` | Check the file metadata and provisioning process without printing its contents. |
| `request_failed` | `1` | Request separate approval to investigate private DNS, TLS trust, access, authentication, rate limiting, or availability. |
| `invalid_response` | `1` | Stop. The response is malformed, too large, or incompatible with the expected schema. Review a sanitized fixture before changing the allowlist. |

Each message begins with `diagnostic failed: `. Error messages never include
argument values, paths, response bodies, response headers, exception text, or
URLs. HTTP errors, including redirects and authentication failures, do not
permit raw response output. Do not retry with verbose HTTP tools or attach the
unfiltered response to an issue.

## Exposure response

If a credential appears in output or was copied into a session or issue:

1. Stop collecting output. Treat the credential as compromised. Record the
   affected application, credential type, time, and storage locations without
   quoting the value or a credential-bearing URL.
2. Notify the operator through the approved private incident channel. Request
   approval before changing credentials, deleting remote content, editing
   issues, or rewriting Git history. Do not repeat the credential in the
   report, even as a screenshot or partial value.
3. After approval, revoke or rotate the credential in its authoritative
   application or provider. Update approved password-manager entries,
   protected credential files, and dependent integrations. Changing a
   diagnostic file alone does not revoke a key.
4. Review copies in terminal recordings, agent sessions, issue history,
   artifacts, Git history, and Service backups. Restrict or remove exposed
   copies through the approved process. Deleting a comment or file does not
   make the old credential safe.
5. With separate approval, verify that the old credential is rejected and the
   replacement works. Perform these checks through an approved interface
   without logging request headers or bodies. Then run the allowlisted
   diagnostic command and check dependent integrations in their interfaces.
   Record only status and time, never old or replacement values.

## Offline validation and limits

The diagnostic tests need only Python's standard library:

```bash
python3 -m unittest discover -s ansible/tests -p test_service_diagnostics.py -v
```

The existing repository entrypoint also discovers these tests from `ansible/`
with `python -m unittest discover -s tests -v`. CI uses that entrypoint.
Tests use fake credentials, protected temporary files, and fake HTTP
transport responses. They do not perform DNS lookups, open network
connections, read real credentials, or download dependencies.

These tests establish output filtering and failure behavior for the fixture
schemas. They do not prove compatibility with the deployed APIs, live
authentication, private routing, provider search success, or credential
rotation. Counts and configured booleans do not prove application health.
Live verification remains an operator step that requires approval.
