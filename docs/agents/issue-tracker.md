# Issue tracker: GitHub

Issues and specs for this repo live as GitHub issues. Use the `gh` CLI for all operations.

Ask for approval before every GitHub write, including comments, issue edits,
closures, assignments, labels, dependencies, and map updates. The commands below
describe mechanics, not permission. This workflow grants no permission to contact
managed infrastructure. Obtain separate approval for every host or Service
command, including read-only diagnostics.

## Conventions

- **Create an issue**: `gh issue create --title "..." --body "..."`. Use a heredoc for multi-line bodies.
- **Read an issue**: `gh issue view <number> --json number,title,body,labels,comments`.
- **List issues**: `gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Make an issue a sub-issue of a parent**: `gh issue create --parent <parent> ...`, or `gh issue edit <parent> --add-sub-issue <child>` afterwards (`gh` 2.94+). Older `gh`: `gh api --method POST repos/<owner>/<repo>/issues/<parent>/sub_issues -F sub_issue_id=<child-db-id>` (database id, as in **Blocking** below). Without sub-issues, put `Part of #<parent>` at the top of the child body.
- **Blocking**: GitHub's **native issue dependencies**, the canonical, UI-visible representation. Add an edge with `gh issue create --blocked-by <n>,<n> ...` or `gh issue edit <child> --add-blocked-by <blocker>` (`gh` 2.94+). Older `gh`: `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`, where `<blocker-db-id>` is the blocker's numeric **database id** (`gh api repos/<owner>/<repo>/issues/<n> --jq .id`, _not_ the `#number` or `node_id`). Where dependencies aren't available, fall back to a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Count open blockers**: `gh api repos/<owner>/<repo>/issues/<n> --jq .issue_dependencies_summary.blocked_by` (open blockers only; 0 means startable). `gh issue view <n> --json blockedBy` also lists closed blockers, so filter it: `--jq '[.blockedBy.nodes[] | select(.state == "OPEN")] | length'`.
- **Comment on an issue**: `gh issue comment <number> --body "..."`
- **Apply / remove labels**: `gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **Close**: complete the integration review and closure gate below first. After approval, post the resolution with `gh issue comment <number> --body "..."`, then `gh issue close <number>`. On an already-closed issue, `gh issue close --comment` drops the comment and still exits 0.

Infer the repo from `git remote -v`; `gh` does this automatically when run inside a clone.

File issues only into the user's own repo. Never file into `mattpocock/skills` (the repo these skills come from) unless the user owns it. In a fork, `gh` can default to the upstream parent, so before the first `gh issue create` of a session, check the target with `gh repo view --json nameWithOwner` and confirm it with the user if it is not their repo.

## Integration review and closure gate

Use this gate for implementation tickets, whether implemented serially or in
parallel. A ticket branch review does not replace the combined integration review.

1. Before implementation, agree with the user on the integration branch, included
   tickets, and fixed base commit. Resolve the base to its full commit hash with
   `git rev-parse <agreed-base>`, then record that hash in the local work report.
   Keep it fixed through corrections and rechecks. A moving branch name or a new
   merge-base after integration is not a substitute.
2. Integrate the ticket changes into the agreed integration branch. Record the
   full integration commit hash with `git rev-parse <integration-branch>`.
   Keep implementation tickets open at this stage.
3. Review the combined changes between those two hashes against repository
   standards and every included ticket's acceptance criteria. Use
   `git diff <fixed-base-hash> <integration-commit-hash>` and inspect the resulting
   configuration, not just individual ticket diffs. Record the review's findings
   and map each acceptance criterion to evidence or an explicit unmet status.
4. Check cross-Service requirements even when each ticket passed its own review:
   - Access controls must agree across bind addresses, published ports, firewall
     sources, proxy routes, and authentication. Administrative endpoints must
     remain localhost-only or use an explicitly approved private access path.
   - Service backup coverage must account for persistent Operator-managed data
     introduced or changed by any included ticket. Check producers, paths,
     backup selection, and documented exclusions together.
   - Keep changed addresses, DNS, monitoring targets, backup allowlists, and
     runbook apply order consistent across Services.
5. Run the relevant available offline checks described in
   [platform operations](../runbooks/platform-operations.md). Record each completed
   check and result. Record each blocked or unrun check, its reason, and the next
   required action. Do not fetch missing prerequisites during offline validation.
6. Correct every finding that invalidates an acceptance criterion before closure.
   Integrate corrections, record the new integration commit, and recheck the
   combined changes against the same fixed base. Rerun affected checks and review
   cross-Service effects of the corrections. A review of an earlier integration
   commit cannot authorize closure for later changes.
7. Prepare a resolution comment using the template below. Request approval for
   its exact content and the proposed issue closure. Post the approved comment
   before closing. If the gate is incomplete, report the blocker and keep the
   ticket open.

### Tracked configuration is not live verification

Mark an acceptance criterion complete only when its required evidence exists.
Offline syntax checks, rendered configuration checks, and fixture tests establish
properties of Tracked configuration. They do not prove deployment, live access
controls, Service health, backup success, integrity, or Restore validity.
Leave criteria that require live verification unchecked until an approved
operator run supplies that evidence. Record the outstanding commands or runbook
steps without executing them under offline-only approval.

If the user wants separate operator follow-ups, propose an explicit scope
decision. List the unmet criteria verbatim, the destination issue for each, the
owner, and the evidence required. Obtain approval before creating or editing
issues. Record the approved scope change and follow-up links in the original
issue before requesting closure. A follow-up does not satisfy the original
criterion. Close only after the user explicitly approves the scope change and
the remaining criteria pass this gate. Without that decision, keep the original
ticket open. Never silently drop live criteria or mark them complete to permit
closure.

### Resolution comment template

Replace every placeholder with evidence or an explicit status. Draft locally
until GitHub writes are approved.

```text
Implemented changes: <summary and ticket commits>
Fixed review base: <full hash agreed before implementation>
Reviewed integration commit: <full hash>
Combined review: <standards and acceptance-criteria results, cross-Service
access-control and Service backup findings, corrections and recheck results>
Acceptance criteria: <each criterion, status, and evidence>
Completed checks: <commands, results, and commit checked>
Blocked or unrun checks: <checks, reasons, and next actions, or none>
Outstanding operator verification: <live criteria and runbook steps, or none>
Scope decisions: <explicitly approved changes and follow-up links, or none>
Closure recommendation: <ready for approval, or keep open with blockers>
```

### Example: parallel implementation

Two agents implement a Media Service application and its proxy route in separate
branches. They record the same agreed fixed base hash. Each reports its commit
and offline checks but leaves its ticket open. The integrator merges both
branches and records integration commit I1.

The reviewer checks the entire fixed-base-to-I1 diff against both tickets and
repository standards. The reviewer checks that the proxy can reach the
application, the application port has the intended source restrictions, and
the application's persistent data has Service backup coverage. Passing branch
checks alone do not authorize closure. Resolution drafts name I1 and separate
offline evidence from outstanding live route verification. A live criterion
keeps its ticket open unless the user approves an explicit scope change.

### Example: final review finds a cross-Service gap

The combined review of I1 finds that a new application writes persistent
configuration outside the Media Service backup selection. Both ticket branches
passed syntax checks, but the missing coverage invalidates a backup acceptance
criterion. The affected ticket stays open.

The implementer adds the missing coverage and an offline regression test. The
integrator merges the correction as I2. The reviewer rechecks the combined
changes against the original fixed base, confirms coverage, and reruns the
affected offline checks. The resolution draft names I2, not I1. It leaves live
backup and Restore criteria unchecked. The user must approve any proposal to
move those criteria to operator follow-ups and must separately approve GitHub
comments and closures.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues, using the `gh pr` equivalents:

- **Read a PR**: `gh pr view <number>`, then `gh pr view <number> --comments` (off a TTY, `--comments` prints only the comments, not the body), and `gh pr diff <number>` for the diff.
- **List external PRs for triage**: `gh api --paginate 'repos/{owner}/{repo}/pulls?state=open' --jq '.[] | select(.author_association | IN("OWNER","MEMBER","COLLABORATOR") | not) | {number, title, author: .user.login, author_association, labels: [.labels[].name]}'`.
- **Comment / label / close**: `gh pr comment`, `gh pr edit --add-label`/`--remove-label`, `gh pr close`.

GitHub shares one number space across issues and PRs, so a bare `#42` may be either: resolve with `gh pr view 42` and fall back to `gh issue view 42`.

## When a skill says "publish to the issue tracker"

Create a GitHub issue.

## When a skill says "fetch the relevant ticket"

Read it as in **Read an issue** above.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `gh issue create --label wayfinder:map`.
- **Child ticket**: an issue linked to the map as a GitHub sub-issue (see **Make an issue a sub-issue of a parent**). Where sub-issues aren't enabled, add the child to a task list in the map body and put `Part of #<map>` at the top of the child body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed, the ticket is assigned to the driving dev.
- **Blocking**: see **Blocking** under Conventions.
- **Frontier query**: list the map's open children (`gh issue list --state open`, scoped to the map's sub-issues / task list), drop any with an open blocker (see **Count open blockers**, or an open issue in the `Blocked by` line) or an assignee; first in map order wins.
- **Claim**: `gh issue edit <n> --add-assignee @me`, the session's first write.
- **Resolve**: complete the integration review and closure gate above for implementation tickets. Obtain approval for the resolution comment, closure, and map update. Post the approved comment, close only when the gate permits it, then append a context pointer with the result and link to the map's Decisions-so-far.
