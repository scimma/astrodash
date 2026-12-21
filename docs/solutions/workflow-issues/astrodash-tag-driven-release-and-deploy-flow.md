---
title: "AstroDash tag-driven release and deploy flow (release or DEV tag -> gitops image.tag -> ArgoCD)"
date: 2026-08-10
last_updated: 2026-12-21
category: workflow-issues
module: Release / CI-CD / GitOps deploy
problem_type: workflow_issue
component: development_workflow
severity: medium
applies_when:
  - "Cutting a DEV test build or a PROD release of AstroDash"
  - "A code change is merged upstream and needs to reach DEV or PROD"
  - "Deciding which tag name and which gitops values file to touch for a rollout"
  - "Opening or merging a gitops merge request and judging when the change is live"
tags: [release, deploy, argocd, gitops, docker-tag, ci-cd, versioning, merge-request, init-data, data-manifest]
---

# AstroDash tag-driven release and deploy flow (release or DEV tag -> gitops image.tag -> ArgoCD)

## Context

AstroDash has two decoupled halves that together make a deploy: a **git tag on
`upstream` builds an image**, and a **gitops `image.tag` change drives the
rollout**. They are separate actions in separate repos, and conflating them (or
doing them in the wrong order) leaves either an image nobody is running or a
values file pointing at an image that does not exist yet. This was first
documented while shipping `v1.1.0` (with its `dev4-v1.1.0` and `dev5-v1.1.0`
test builds).

**Updated 2026-12-01.** The gitops side no longer works by committing to `main`.
Every gitops change now goes through a merge request on
`ncsa-caps-rse/astrodash-k8s-gitops`, merged by the maintainer. The usage-metrics
rollout ran the whole cycle this way: DEV bumps to `dev3`/`dev4`/`dev5-v1.3.0`
(!7, !9, !10), DEV enable (!11), the PROD `v1.3.0` bump (!12) and the PROD
enable (!13).

## Guidance

**Two axes, two tag shapes.** `.github/workflows/docker_image_workflow.yml`
fires only on tags matching two patterns (its `on.push.tags` list):

- `dev[0-9]-v<X.Y.Z>` -> builds `registry.gitlab.com/ncsa-caps-rse/astrodash-k8s-gitops:<tag>` **and** `:dev`
  (one digit only: a `dev10-` tag builds nothing, as `docs/admin/updating-data-files.md` Step 5 notes)
- `v<X.Y.Z>` -> builds `...:<tag>` **and** `:latest`

Tag-shape convention: **DEV tags are lightweight** (with one exception,
`dev7-v1.2.0`), and **release tags `v1.0.0` through `v1.2.0` are annotated**
with message `"vX.Y.Z SCiMMA Astrodash"`. `v1.3.0` and `v1.4.0` were pushed lightweight. The
build workflow fires on either kind, so the shape is convention only; prefer an
annotated release tag.

**DEV can also run an image CI never built.** An image built and pushed by
hand (`docs/admin/updating-data-files.md` Step 5, Option B) carries an opaque
`build-<YYYYMMDD>-<N>` tag, and DEV has run such tags since 2026-12. For one,
steps 1 and 2 of the order below become "confirm the tag is in the registry".
Its footer links to a GitHub release page that does not exist, so the check is
that the footer shows the tag, not that the link resolves. Moving DEV from such
an image back to a CI-built DEV tag replaces whatever the hand-built image
contained, so confirm with the maintainer first.

**Push tags to `upstream`, not `origin`.** The build only runs where the GitLab
registry secrets live -- the canonical `scimma/astrodash` repo. A tag pushed to
`origin` builds nothing. The machine account cannot push to `upstream`, so the
maintainer creates and pushes every build tag.

**The rollout is a one-line gitops change, landed by merge request.** The deploy
repo is `../astrodash-k8s-gitops`; both ArgoCD apps track `targetRevision: HEAD`
(the default branch `main`) with `path: apps/astrodash`
(`astrodash-k8s-gitops/argocd-apps/astrodash-*.yaml`). Change the environment's
`image.tag` (paths below are in the gitops repo, not this one):

- DEV -> `apps/astrodash/values-dev.yaml` (`pullPolicy: Always`)
- PROD -> `apps/astrodash/values-prod.yaml` (`pullPolicy: IfNotPresent`)

Make the change on a feature branch cut from the canonical `main` and open a
merge request into `ncsa-caps-rse/astrodash-k8s-gitops` `main`. An agent pushes
that branch to the machine account's fork (the `bot` remote) and opens the MR
with `glab`; a human operator can push the branch to the canonical project
instead (`docs/admin/updating-data-files.md`, Step 7). Either way the maintainer merges
it. Do not commit to the gitops `main` directly; whatever reaches it is
deployed. The
gitops project runs no pipeline, so an MR shows no checks: put the `helm
template` render diff for the affected environment in the MR description
instead, so the reviewer can see exactly what will change in the cluster.

**Merged is not deployed.** ArgoCD polls `main` on the Argo CD chart's default
reconciliation interval (`timeout.reconciliation: 120s` with up to `60s` of
jitter); `infrastructure/argocd/values.yaml` in the gitops repo does not
override it, so both clusters behave the same.
Observed delays from merge to sync run from about two minutes (2026-12-01: !12
merged 14:08 UTC, new pod started 14:10) to over four (2026-12-10, the `v1.4.0`
PROD bump !16: merged 16:51:59, sync started 16:56:16, pod Ready 16:57:27). Wait about
five minutes before suspecting a problem. Until the footer shows the new tag,
report the change as merged, not live.

**"Synced" right after a merge can describe the previous commit.** In the
`v1.4.0` rollout the Application showed `Synced`/`Healthy` 40 seconds after the
merge, with the old pod still running, because ArgoCD had last reconciled five
seconds *before* the merge. Compare the synced revision with the merge commit
instead of reading the status column:

```bash
kubectl -n argocd get application astrodash -o jsonpath='{.status.sync.revision}'
# must equal the gitops merge commit SHA before Synced means anything
```

**Expect a short outage on every rollout.** The web Deployment uses the
`Recreate` strategy (`apps/astrodash/templates/deployment-app.yaml` in the gitops repo), because
the data volume cannot attach to two pods at once. The old pod stops before the
new one starts, and the new pod's `init-data` container downloads any data
files the release added or changed in the manifest before the web container
starts. A release that adds data therefore has a longer outage: `v1.3.0` added
about 1.2 GB; `v1.4.0` added or changed about 415 MB and was down for about a minute.

**A release's new data is never copied onto the volume by hand.** Data reaches
a cluster only through the bucket and the manifest baked into the image
(`app/entrypoints/astrodash-data.json`, written by `initialize_data.py
manifest`; procedure in `docs/admin/updating-data-files.md`). A handoff note
listing "new files" and free space on PROD's volume is about headroom, not a
copy step; the `v1.4.0` rollout briefly planned a hand copy from such a note.
To confirm before the PROD MR that `init-data` will find everything, diff the
manifest between the old and new tags, then check each added or changed object
anonymously at its pinned version:

```bash
git show v1.4.0:app/entrypoints/astrodash-data.json > new.json
# for each new or changed entry: path, version_id, etag, size
curl -sI "https://js2.jetstream-cloud.org:8001/astrodash/init/data/<path>?versionId=<version_id>"
# expect 200, an ETag equal to the manifest's etag (ignoring the quotes), Content-Length equal to its size
```

**End-to-end order (DEV shown; PROD is identical with the `v<X.Y.Z>` tag and
`values-prod.yaml`):**

1. Maintainer: `git tag dev5-v1.1.0 <commit>` (lightweight), then `git push upstream dev5-v1.1.0`
2. Wait for the Actions build to go green **before** opening the gitops MR, or
   ArgoCD pulls a tag that is not in the registry yet
   (`gh run watch <id> --repo scimma/astrodash`)
3. Gitops feature branch: `values-dev.yaml` `tag:` -> `dev5-v1.1.0`, commit,
   push to the fork, open the MR with the render diff
4. Maintainer merges; ArgoCD syncs within about five minutes (check the synced
   revision, not just the status)
5. Verify the rollout (below)

**Verify via the footer, not `/healthz`.** `settings.APP_VERSION` resolves from
the `APP_VERSION` env var, which the Helm chart sets from `.Values.image.tag`,
falling back to the literal `local` (`resolve_app_version` in
`app/astrodash_project/settings.py`). The rendered surface is the footer, which
links to `releases/tag/{% app_version %}` in
`app/astrodash/templates/astrodash/base_site.html`. Despite references to a
`/healthz` payload in code comments (`resolve_app_version`'s docstring and
`app/astrodash/tests/test_monitoring.py`, which calls that builder dormant),
**no `/healthz` route is registered** -- that path 404s. Scrape the footer instead:

```bash
curl -s https://astrodash-dev.scimma.org/astrodash/ \
  | grep -oE 'releases/tag/[^"]+' | head -1   # -> releases/tag/dev5-v1.1.0
```

Expect a window during the rollout where the pod is restarting and the scrape
returns nothing before the new tag appears.

## Why This Matters

The build axis and the deploy axis are independent, so the failure modes are
silent: tag `origin` and nothing builds; open the gitops MR before the build
finishes and a quick merge leaves ArgoCD stuck in ImagePullBackOff; edit the
wrong values file and the other environment moves. The merge-request step adds
one more gap that is easy to misreport: a merged MR is not yet a running pod.
Knowing that a deploy is exactly "tag upstream -> confirm image -> MR the
`image.tag` change -> maintainer merges -> ArgoCD reconciles -> footer shows the
tag" turns a multi-repo, multi-actor process into unambiguous steps, and makes
the DEV-then-PROD promotion (same commit, `dev[N]-vX.Y.Z` then `vX.Y.Z`) routine.

## When to Apply

- Promoting a merged change to DEV for testing, then to PROD
- Any time the running version needs to change (the footer version is the check)
- Reporting on a gitops MR: say whether it is merged, synced, and live
- Diagnosing "I pushed a tag but nothing deployed" (wrong remote, or the gitops
  MR not merged yet) or "ArgoCD can't pull the image" (merged before the build
  was green)

## Examples

DEV test build:

```bash
# maintainer, in astrodash:
git tag dev5-v1.3.0 602543b                 # lightweight dev tag
git push upstream dev5-v1.3.0               # builds :dev5-v1.3.0 and :dev
# ... build green ...
# gitops, on a feature branch cut from the canonical main:
#   values-dev.yaml  tag: dev4-v1.3.0 -> dev5-v1.3.0
git commit -am "chore: update dev image tag to dev5-v1.3.0"
git push bot chore/dev-image-dev5-v1.3.0:chore/dev-image-dev5-v1.3.0
glab mr create --repo ncsa-caps-rse/astrodash-k8s-gitops \
  --head skoranda-agent/astrodash-k8s-gitops \
  --source-branch chore/dev-image-dev5-v1.3.0 --target-branch main \
  --title "chore: update dev image tag to dev5-v1.3.0" --description "<render diff>" --yes
```

PROD release (same commit, promoted after DEV testing):

```bash
# maintainer, in astrodash:
git tag -a v1.3.0 -m "v1.3.0 SCiMMA Astrodash" 602543b   # preferred; the real v1.3.0 was pushed lightweight
git push upstream v1.3.0                                   # builds :v1.3.0 and :latest
# gitops feature branch: values-prod.yaml  tag: v1.2.0 -> v1.3.0, then MR as above
```

## Related
- Repo CLAUDE.md "Versioning (APP_VERSION)" and "Deployment and the gitops repo" sections
- `docs/solutions/workflow-issues/push-rejected-workflow-scope-stale-fork.md` (historical: a fork branch push rejected for a missing `workflow` scope; cannot occur on the current `bot` path)
- `docs/plans/2026-11-20-0725-feat-usage-metrics-influxdb-plan.md` (the rollout that exercised the merge-request flow end to end)
- Companion gitops repo: `../astrodash-k8s-gitops` (Helm chart, per-env values, ArgoCD apps)
- `docs/admin/updating-data-files.md` (uploading data to the bucket and regenerating the manifest that `init-data` follows)
