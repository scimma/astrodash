---
title: "Fork push rejected for `workflow` scope when origin/main lags upstream"
date: 2026-08-10
last_updated: 2026-12-21
category: workflow-issues
module: Git fork workflow / GitHub Actions
problem_type: workflow_issue
component: development_workflow
severity: medium
applies_when:
  - "Pushing a feature branch to a fork (origin) whose main is behind upstream/main"
  - "The commit range between origin/main and the branch touches .github/workflows/"
  - "Authenticating to GitHub with a Personal Access Token that lacks the workflow scope"
tags: [git, github, workflow-scope, fork, personal-access-token, ci]
---

# Fork push rejected for `workflow` scope when origin/main lags upstream

## Context

**The setup this happened in is gone.** In 2026-08 this repo used a fork-based
workflow: `origin` was the maintainer's fork (`github.com/skoranda/astrodash`),
`upstream` canonical (`github.com/scimma/astrodash`), and the VM pushed feature
branches to `origin` over HTTPS with a `GH_TOKEN` Personal Access Token that
lacked the `workflow` scope. Today the VM has no `GH_TOKEN`, `origin` is
read-only to it, and branches go to the `skoranda-agent` fork (the `bot`
remote) with that account's `gh` token, which carries the `workflow` scope, so
this rejection cannot occur on the current path (scimma/astrodash#102 pushed a
`.github/workflows/` edit through `bot` without it). `bot/main` lags
`upstream/main` too, so the diagnosis below reads `bot/main..<branch>` there.
The mechanism below still
applies to any push made with a token that lacks the `workflow` scope, to any
fork whose default branch lags `upstream`.

What happened then:

While preparing a one-line footer fix (issue #51), the branch push to `origin`
was rejected outright:

```
 ! [remote rejected] fix/footer-nsf-disclaimer -> fix/footer-nsf-disclaimer
   (refusing to allow a Personal Access Token to create or update workflow
    `.github/workflows/docker_image_workflow.yml` without `workflow` scope)
error: failed to push some refs to 'https://github.com/skoranda/astrodash.git'
```

The single commit on the branch touched only a Django template
(`app/astrodash/templates/astrodash/base_site.html`) -- nothing under
`.github/workflows/`. The rejection was confusing because the *change* had no
workflow files in it.

## Guidance

The push carries every commit the target ref does not already have, not just
the branch's own commit. When `origin/main` lags `upstream/main`, a branch cut
from the up-to-date local `main` drags along all the intervening merged commits
-- and if any of those touched `.github/workflows/`, GitHub's PAT
`workflow`-scope guard rejects the **entire push**, even though your own commit
is innocent.

Diagnose by listing what the branch adds over the *remote* target and filtering
to workflow paths:

```bash
git fetch origin
git log --oneline origin/main..<branch>                      # full pushed range
git log --oneline origin/main..<branch> -- .github/workflows/ # the offenders
```

If the second command prints anything, that is what trips the guard.

Preferred fix -- get `origin/main` current so the branch's unique range no
longer includes workflow commits (in the 2026-08 setup, the maintainer pushed
`origin/main` up to `upstream/main` from a context that had `workflow` scope):

```bash
# after origin/main is fast-forwarded to upstream/main:
git fetch origin
git log --oneline origin/main..<branch> -- .github/workflows/   # now empty
git push -u origin <branch>                                       # succeeds
```

With `origin/main == upstream/main`, the branch's only unique commit is your
own change, the pushed range contains no workflow files, and the scope guard is
never triggered.

Alternative fixes (not used here): grant the PAT the `workflow` scope, or push
from an SSH-keyed context that is not subject to the PAT-scope guard.

## Why This Matters

The error names a workflow file and a missing scope, which misleads you toward
"my change edited a workflow" or "regenerate the token" -- when the real cause
is that the *fork's default branch is stale*. Understanding that a push is
evaluated over the full `remote..branch` commit range (not just your commit)
turns a baffling rejection into a one-line diagnosis, and points at the correct
remedy: sync the fork, don't broaden the token's scope. Keeping a PAT narrow
(no `workflow` scope) is the safer default; syncing `origin/main` preserves that
posture instead of widening the token to work around a stale fork. The current
`bot` setup takes the other route on purpose: its token carries `workflow`, and
the safeguard is that GitHub lets that account write only to its own fork.
Syncing the fork stays the fix whenever a token is deliberately kept narrow.

## When to Apply

- A `[remote rejected] ... without 'workflow' scope` push failure on a branch
  whose own diff contains no `.github/workflows/` changes
- Any fork whose `main` has fallen behind `upstream` and accumulated merged
  CI/dependency (e.g. Dependabot) commits that edited workflow files
- Before reaching for a broader token scope -- check the stale-fork cause first

## Examples

Before (origin/main stale -- push carries 30 commits, 10 touching workflows):

```
$ git log --oneline origin/main..fix/footer-nsf-disclaimer -- .github/workflows/
3489fd4 Merge pull request #53 ... docker/login-action-4.5.2
edc4bf2 Merge pull request #52 ... actions/checkout-7
e70261a ci: add a GitHub Actions test gate on pull requests and merges
... (7 more)
$ git push -u origin fix/footer-nsf-disclaimer
 ! [remote rejected] ... without `workflow` scope
```

After (origin/main fast-forwarded to upstream/main -- branch adds one commit):

```
$ git log --oneline origin/main..fix/footer-nsf-disclaimer
357e483 fix: update footer NSF disclaimer wording
$ git log --oneline origin/main..fix/footer-nsf-disclaimer -- .github/workflows/
$ git push -u origin fix/footer-nsf-disclaimer
 * [new branch]      fix/footer-nsf-disclaimer -> fix/footer-nsf-disclaimer
```

## Related
- Repo-root CLAUDE.md "Git workflow" section (current remotes: the `bot` push target, no `GH_TOKEN`, the HTTPS rewrite). It is gitignored, so it exists only in the maintainer's checkout, not in clones.
- upstream issue scimma/astrodash#51 (the footer change that surfaced this)
