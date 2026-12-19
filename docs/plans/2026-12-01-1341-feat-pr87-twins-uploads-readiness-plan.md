---
title: PR 87 Spectral Twins Uploads Readiness - Plan
type: feat
date: 2026-12-01
topic: pr87-twins-uploads-readiness
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# PR 87 Spectral Twins Uploads Readiness - Plan

## Goal Capsule

- **Objective:** Researchers on PROD can upload their own spectra to the Spectral Twins explorer and get their DAEP twins in any of the three datasets, alongside the reviewed literature phases and the reworked explorer from scimma/astrodash#87. The site stays responsive, usage stays counted, and the author keeps credit for the work.
- **Means:** #87 lands as itself. `main` is merged into the author's branch `hnemeh:wiserep-twins-update`, fix commits go on top, and the maintainer pushes them as a fast-forward.
- **Product authority:** The maintainer decides scope. The explorer's UI and analysis behavior stay as the author wrote them in #87.
- **Open blockers:** U10 waits on the author's Observer-Frame and Multi-Object run directories (R4). Everything before it can be built now.
- **Execution profile:** One app PR, scimma/astrodash#87 itself, built on a local branch cut from `pr-87` (head `596cb17`), plus two gitops merge requests on ncsa-caps-rse/astrodash-k8s-gitops (DEV trial, then PROD). Data files reach the bucket through the maintainer.
- **Stop conditions:** Stop and ask if an author commit would have to change, if a delivered checkpoint fails weights-only loading or the bundle tool's validation, if PROD's measured memory cannot fit two concurrent uploads plus a free worker within a node's capacity, or if any step needs a push, bucket upload, merge or cluster change.
- **Who finishes:** The agent implements, tests and commits locally, and opens the gitops MRs from the bot fork. The maintainer pushes the branch to `hnemeh:wiserep-twins-update`, uploads data to the bucket, tags images, approves the privacy wording, and merges #87 and the MRs.

---

## Product Contract

### Summary

Finish #87 so it can go to PROD with uploads working. The DAEP models ship through the data pipeline. Upload limits are sized to one request, and uploads may run concurrently. The reviewed literature catalog goes back to the data volume. Explorer usage reporting survives the move to a static script, and upload searches are counted without file names.

### Problem Frame

#87 (hnemeh, opened 2026-11-26, two commits, CI green, unreviewed) does three things: it adds uploaded-spectrum twins search across the three DAEP datasets, it replaces the literature catalog with a reviewed six-field version, and it reworks the explorer, moving about 2,000 lines of inline JavaScript into a static file.

As submitted it cannot go to PROD. It conflicts with `main` in two files, because 29 commits have landed since it branched (6c51896). The upload code reads model checkpoints from `/mnt/daep-models/`, which only a local compose overlay provides, so every request on DEV or PROD would fail. The public upload routes accept up to 30 files and 256 MB and run inference in the request, so a few large uploads can occupy both of PROD's web workers. The catalog moves into Git as a 2 MB file served uncompressed and uncached on every explorer load, reversing the #81 decision that put it on the data volume with a gzip copy. The upload code has no tests. And the usage metrics that went live on PROD on 2026-12-01 lose their explorer selection hooks, which sit in the inline script #87 removes, while the new upload search is not counted at all.

### Key Decisions

- **Uploads ship to PROD in this work.** Governs R3, R4, R5, R6. (session-settled: user-directed -- chosen over deferring uploads to a separate PR and over a DEV-only switch: the feature is wanted for the community now.)
- **#87 lands as itself, with `main` merged in rather than rebased.** The author's two commits stay unchanged and the maintainer pushes a fast-forward. Governs R1. (session-settled: user-directed -- chosen over rebasing with a force-push, a superseding bot PR, and asking the author to rebase: keeps their commits and #87 as the landing record, as with #81.)
- **The model checkpoints are published through the public data bucket.** Governs R4. (session-settled: user-directed -- chosen over asking the author first and over a private delivery path: simplest, and the maintainer accepts that the weights become publicly downloadable.)
- **Concurrent uploads are allowed; capacity comes from scaling, not serialization.** Within this work, scaling means sizing PROD's single web pod; each visitor is limited to one upload at a time, and site-wide concurrency is capped at the sized capacity, which rises with the worker count. Governs R5, R17, R18, R20. (session-settled: user-directed -- chosen over allowing one upload inference at a time site-wide: the service should support many simultaneous users, and PROD will scale to meet use.)
- **Multi-node scaling is separate work, tracked by an issue.** Governs R16. (session-settled: user-approved -- chosen over making the web tier horizontally scalable now: the ReadWriteOnce data volume makes it a storage change in the gitops chart, larger than this PR.)
- **The reviewed catalog lives on the data volume.** Governs R9, R10, R11. (session-settled: user-directed -- chosen over accepting #87's in-repo catalog: keeps the #81 decision, the gzip copy, and the catalog out of Git and the page.)
- **Upload searches are recorded without file names.** Governs R13, R14. (session-settled: user-directed -- chosen over recording file names and over not recording uploads: counts the use for funding reports while recording as little as possible.)
- **Only a completed upload search is a usage event; the metadata preview step records nothing.** Governs R13.

### Requirements

**Landing**

- R1. #87 merges as the landing record. The author's two commits are unchanged, `main` is merged into their branch with both conflicts resolved, and every fix is a separate commit on top.
- R2. Before the maintainer pushes, a comment on #87 tells the author what the added commits change and why.

**Uploads**

- R3. An uploaded spectrum returns its twins in each of the three datasets (Rest-Frame, Observer-Frame, Multi-Object) on DEV and on PROD.
- R4. The three DAEP model run directories reach the data volume through the bucket and the data manifest, like every other data file.
- R5. Upload limits (file count, per-file size, ZIP members, and total decompressed bytes across the whole request, checked before each member is read) are sized so an upload at the limit finishes within a completion target well under the worker timeout, measured under PROD's web pod limits. Uploads from different visitors may run at the same time.
- R6. When a dataset's model files are missing or fail their reference check, the upload returns a clear error for that dataset and the rest of the explorer keeps working.
- R7. Uploaded files and their contents are never stored or logged; inference runs on them in memory and they are discarded.
- R8. The upload code is covered by tests the CI suite runs: limit enforcement including the whole-request decompressed limit, ZIP safety (traversal, encrypted, nested and oversized members), unsupported files, the per-visitor cap (R18), weights-only checkpoint loading (R19), and the inference path with a stand-in model.
- R17. PROD's web pod is sized in the gitops values (gunicorn worker count, CPU and memory limits, thread setting) so that two uploads at the limit running at once leave at least one worker free for other pages, with every worker's loaded models within the pod's memory limit.
- R18. Each visitor (browser session) may have one upload in progress at a time; a second upload while the first runs is refused with a message to wait.
- R19. The DAEP checkpoints load weights-only, as the DASH and 1D CNN models do; a checkpoint that needs full unpickling is refused rather than loaded.
- R20. At most one fewer upload than there are web workers runs at once across the site; an upload over that ceiling is refused with a message that the service is busy and to retry shortly. The ceiling follows the configured worker count, so it rises when workers are added.

**Literature catalog**

- R9. The reviewed six-field catalog from #87 replaces the current catalog on the data volume, with its gzip copy, installed through the data manifest. It is not committed to the repo.
- R10. When the catalog is absent or fails to load, the explorer still works and every literature-phase cell reads N/A.
- R11. The author's catalog tool (validate, export, update) keeps working, producing the data-volume file instead of a committed one.

**Usage metrics**

- R12. The explorer still records each object selection and matched pair, as it does on `main` today, after its script moves to a static file.
- R13. Each completed upload search records one Spectral Twins event carrying the time, the dataset, the number of spectra and the number matched. It records no file names and no file contents, and identity follows the existing consent rules. These events count in the Spectral Twins figures, and `usage_report` prints the number of upload searches and spectra searched in the period.
- R14. The privacy notice names upload searches and what they record. The wording is approved by the maintainer before #87 merges, because recording is already on in PROD.

**Explorer**

- R15. The UI rework, layout, plot defaults and shorter dataset labels ship as the author wrote them.

**Follow-up**

- R16. The limitation that the web tier cannot scale across nodes while the data volume is ReadWriteOnce, which is also why rollouts use Recreate, is tracked in scimma/astrodash#94 (filed 2026-12-01).

### Acceptance Examples

- AE1. **Covers R5.** **Given** an upload over the count or size limit, **when** it is submitted, **then** it is refused with a message naming the limit and no inference runs.
- AE2. **Covers R5.** **Given** two researchers upload at the same time within the limits, **then** both get results, and neither is told the service is busy.
- AE3. **Covers R6.** **Given** the Multi-Object model files are missing, **when** a researcher uploads against Multi-Object, **then** they get an error for that dataset, and Rest-Frame uploads and the rest of the explorer still work.
- AE4. **Covers R13.** **Given** a visitor who accepted the consent banner, **when** their upload of 3 spectra matches 2, **then** one twins event is recorded with the dataset, 3 spectra, 2 matched and their visitor ID, and no file name.
- AE5. **Covers R13.** **Given** a visitor who only runs the metadata preview and never searches, **then** no event is recorded.
- AE6. **Covers R10.** **Given** the catalog file is missing from the data volume, **then** the explorer loads and the literature-phase column reads N/A.
- AE7. **Covers R17.** **Given** two uploads at the limit are running on PROD, **when** another visitor loads the classify page or the explorer, **then** it is served without waiting for either upload to finish.
- AE8. **Covers R18.** **Given** a visitor's upload is still running, **when** the same browser submits another, **then** it is refused with a message to wait, and the first upload completes normally.
- AE9. **Covers R20.** **Given** uploads are running at the ceiling, **when** another browser submits one, **then** it is told the service is busy and to retry shortly, and pages still load.

### Success Criteria

- On PROD, an uploaded spectrum returns twins in all three datasets, and the footer shows the release that carries #87.
- `usage_report` for PROD shows explorer selections and upload searches after the release.
- The explorer page HTML stays under 100 KB uncompressed for every dataset, the bar #81 set.

### Scope Boundaries

- Running more than one web pod or node: scimma/astrodash#94 (R16).
- A request rate limit beyond R18's one-upload-per-visitor cap. No request rate limit runs today: the limiter in the app's core middleware module is unwired code from before the move to Django, and the ingress sets none.
- Moving inference off the request thread, or queuing it.
- Keeping uploaded spectra, or an API route for uploads.
- A product review of the UI rework beyond checking that it works (R15).
- Re-training or changing the DAEP models or the cosine-neighbor search.

### Dependencies / Assumptions

- The author supplies the Observer-Frame and Multi-Object model run directories (`best_ckpt.pt`, `cfg_used.json`, `latent_raw_z_best.npz`, `data_meta.json`) and agrees to their publication. The Rest-Frame encoder is already in the bucket: the deployed Rest-Frame bundle records its hash. The maintainer uploads the new files and the reviewed catalog to the bucket.
- The author allowed maintainer edits on #87 (`maintainerCanModify` is true), so the maintainer can push to their branch.
- The DAEP model code is already in the repo at `app/astrodash/infrastructure/ml/classifiers/daep/`, so no code is loaded from the data volume. #87 loads the checkpoints with full unpickling, as the existing latent classifier does, which would let a crafted checkpoint run code; R19 removes that.
- PROD runs one web pod (today 2 gunicorn workers, a 300 s timeout, 500m CPU and a 1536Mi memory limit, against DEV's 1 CPU and 6Gi), and each worker loads the models it uses into memory, so the pod's memory and CPU limits bound how many uploads can run at once.
- Assumed: the author accepts their catalog tool being rewired to the data-volume file (R11).

### Outstanding Questions

**Resolve Before Implementation**

- The author must deliver the Observer-Frame and Multi-Object run directories (R3, R4). U10 waits on them; U1 to U9 do not.

**Deferred to Implementation**

- The upload completion target, the exact limits, and PROD's worker count and pod limits, measured in U11 under PROD's pod limits (R5, R17).

### Sources / Research

- scimma/astrodash#87, head `596cb17`, merge base `6c51896`.
- `docs/plans/2026-11-10-0559-feat-pr81-twins-viewer-readiness-plan.md`: the #81 decisions on the catalog's location and the page-size bar.
- `docs/plans/2026-11-20-0725-feat-usage-metrics-influxdb-plan.md`: the twins events, consent rules and privacy notice that R12 to R14 extend.
- `app/astrodash/templates/astrodash/privacy.html`: the current wording R14 changes.
- Gitops chart `apps/astrodash/templates/deployment-app.yaml` (Recreate) and `pvc-data.yaml` (ReadWriteOnce): the R16 limitation.

---

## Planning Contract

Product Contract preservation: unchanged except Dependencies and Outstanding Questions, resolved in place with research findings (the Rest-Frame encoder is already published; the remaining items are answered by the KTDs below).

### Key Technical Decisions

- KTD1. **Upload matching reuses main's prepared server bundle and metric.** Each dataset's references are the row-aligned, token-normalized latents and index that `prepare_twins_bundle` writes to its server directory, scored with `daep_bundle.latent_distances`, the metric behind the explorer's precomputed twins. A dataset passes its reference check when its server index's `bundle_id` equals its public `bundle.json` `bundle_id`; otherwise it returns the R6 error. #87's `_reference_check` and `DaepIndex` (raw `latent_raw_z_best.npz`, row i assumed to be metadata row i, whole-vector cosine, two 70 MB JSON parses per mode per worker) are removed. Governs R3, R6. Rationale: one metric across the explorer, and no unaligned-row risk.
- KTD2. **Per-dataset model and server-latent locations live on the `TwinsDataset` registry, backed by Settings fields with absolute defaults under `/mnt/astrodash-data/`.** Rest-Frame uses the published `pre_trained_models/latent/z/encoder.pt` and `explorer/daep_server/`. Observer-Frame and Multi-Object get sibling paths of the same shape. This replaces #87's `RUNS` and `BUNDLES` dicts, its `/mnt/daep-models/*` paths and its raw `os.environ` read, as CLAUDE.md requires. Governs R3, R4.
- KTD3. **The encoder is built with main's `classifiers/daep` `build_daep`, run phase-off, and loaded with `classifiers/utils.torch_load(weights_only=True)`.** `app/TwinsModel_Universal.py`, its `sys.path` handling and `docker/docker-compose.daep.yaml` go. #87's phase-off patch stays, because the bundle latents came from the phase-off forward. Research confirmed the published checkpoints contain only allowlisted types; their tensors were saved on `cuda:0`, so `map_location` stays. Governs R19.
- KTD4. **Server latents are memory-mapped read-only, and encoders load lazily once per worker per dataset.** Memory-mapping lets gunicorn workers share the latent pages through the page cache instead of each holding about 160 MB per dataset. Governs R5, R17.
- KTD5. **Upload limits are enforced before and during reading, and uploads never touch disk.** `CsrfViewMiddleware` parses the whole multipart body before a view runs, so each upload route is a `csrf_exempt` outer view that rejects an over-limit `CONTENT_LENGTH` with 413 and installs a byte-capped, in-memory upload handler that also stops at the file-count limit, then calls a `csrf_protect` inner view. This is Django's documented upload-handler pattern. Each file and ZIP member is then read through a bounded streaming reader that draws on one decompressed-byte budget for the whole request, following `infrastructure/wiserep/parsing.py`'s `_read_member_bounded`. Preflight and match share both. Header sizes in a ZIP are never trusted. Governs R5, R7.
- KTD6. **The per-visitor cap is an atomic `cache.add` keyed on a SHA-256 hash of the request's CSRF cookie, with a TTL a little over the gunicorn timeout, released in `finally`, and taken by both preview and match.** The explorer page sets that cookie, every accepted upload POST must carry it, and all tabs in one browser share it; the explorer never creates a session, so a session key would miss the first concurrent upload. The raw cookie value is never stored. A site-wide ceiling (R20) is a second atomic counter in the same cache, sized from the configured worker count and taken after the browser lock, also released in `finally`. When the cache is unreachable both caps fail open and log a warning, matching main's Redis precedent (`wiserep/client.py`, `spectrum_service.py`); CI and slim profiles have no Redis. Nothing is stored in the session, so the session-key guard is unaffected. Governs R18, R20.
- KTD7. **The catalog goes back to main's data-volume serving.** The `daep_twins_literature_dir` setting, middleware serving with the `.gz` sibling, and `literatureUrl` only when installed are restored. The page reads `CONFIG.literatureUrl` with normal caching, and the six-field rows are kept. The bucket path stays `explorer/daep_literature/`, so #87's rename to `phase_literature/` is reverted. The committed JSON, the `twins_reviewed_literature` view and its route are removed. Governs R9, R10.
- KTD8. **Upload searches are a new event, `twins_upload`, with integer fields `spectra` and `matched` declared in the line-protocol field types.** Undeclared fields are silently dropped. The event joins the report's twins events, so it counts researchers but no supernovae, because it carries no designation. `usage_report` prints upload searches and spectra searched. Governs R13.
- KTD9. **Main's selection hooks are ported into `spectral_twins_app.js` at the equivalent handlers.** Uploaded entries (the `Uploaded: <name>` keys and `upload:` ids) are skipped so user file names are never reported. Upload-only controls report nothing. Governs R12, R13.
- KTD10. **The catalog tool moves to `app/twins_pipeline/`, following the `app/wiserep_scrape/` precedent, with its tests in `app/astrodash/tests/`.** Its default catalog path comes from Settings, and its live check targets the served catalog URL. Governs R8, R11.
- KTD11. **`specutils` is kept and pinned exactly.** #87 uses its flux-conserving resampler to match training preprocessing. The pin is the version that resolves in the current image.
- KTD12. **PROD sizing is a `web:` block plus `OMP_NUM_THREADS` in `values-prod.yaml`.** The numbers come from U11's measurement in a container held to the candidate CPU and memory limits. DEV gets the same limits for the trial, so DEV results predict PROD. Governs R17.

### High-Level Technical Design

The upload-match request, in order. Each gate refuses before more work is spent.

```mermaid
flowchart TD
  A[POST twins/upload-match, before CSRF parsing] --> B{Declared length within R5?}
  B -- no --> X1[413 naming the limit]
  B -- yes --> B2[In-memory capped upload handler, then CSRF check KTD5]
  B2 -- count or bytes over --> X1
  B2 --> C{cache.add browser lock KTD6}
  C -- held by this browser --> X2[409 wait for your upload]
  C -- added, or cache down: fail open --> D[Bounded streaming read, shared decompressed budget KTD5]
  D -- budget exceeded --> X3[413, lock released]
  D --> E[Preprocess and resample, as in #87]
  E --> F[Encoder for dataset: weights-only, cached per worker KTD3]
  F -- model files missing --> X4[Dataset error R6, lock released]
  F --> G[Score against memory-mapped server latents with latent_distances KTD1, KTD4]
  G --> H[JSON results]
  H --> I[Record twins_upload event KTD8, release lock]
```

Delivery order across the two repositories and the bucket:

```mermaid
flowchart LR
  U1[U1 merge main] --> U2[U2 catalog] & U3[U3 matching] & U7[U7 JS hooks] & U8[U8 tool]
  U3 --> U4[U4 limits] --> U5[U5 cap] --> U6[U6 usage event]
  U2 & U6 & U7 & U8 --> U9[U9 cleanup and docs]
  AUTH[author run dirs] --> U10[U10 data and manifest]
  U9 & U10 --> U11[U11 measure] --> U12[U12 push and DEV MR] --> U13[U13 PROD MR]
```

### Assumptions

- The Observer-Frame and Multi-Object deliveries match their deployed public bundles row for row. U10 checks this by building each server bundle against the deployed public bundle and requiring the same `bundle_id`, and a mismatch stops the work.
- One web pod can be sized to meet R17 within a node's capacity. U11 tests this, and the stop condition covers a failure.

---

## Implementation Units

All app units commit on a local branch cut from `pr-87` at `596cb17`. The author's two commits are never changed. Gitops units commit on feature branches cut from the canonical gitops `main`.

### U1. Merge main into the author's branch

- **Goal:** The branch contains main's 29 newer commits with both conflicts resolved and the suite green, before any fix lands.
- **Requirements:** R1.
- **Dependencies:** none.
- **Files:** `app/astrodash/urls.py`, `app/astrodash/templates/astrodash/explorer/_spectral_twins_app.html`, `app/astrodash/ui_views.py`.
- **Approach:**
  1. Merge `upstream/main` into the branch with a merge commit.
  2. In `urls.py`, keep both route sets.
  3. In the template, take #87's version, which moves the script to the static file. Main's inline hooks are re-added by U7, and the view must keep main's `selectionReportUrl`, `datasetId` and `csrfToken` config keys.
- **Patterns to follow:** the #81 landing (`docs/plans/2026-11-10-0559-feat-pr81-twins-viewer-readiness-plan.md`).
- **Test scenarios:**
  - The existing suite passes on the merge commit, including `ExplorerConfigTests`.
- **Verification:** the merge commit has two parents, the suite passes, and the author's commits are unchanged.

### U2. Catalog back on the data volume

- **Goal:** The reviewed catalog is served from the data volume as #81 decided, and nothing about it is committed.
- **Requirements:** R9, R10 (KTD7).
- **Dependencies:** U1.
- **Files:** `app/astrodash/ui_views.py`, `app/astrodash/urls.py`, `app/astrodash/static/astrodash/explorer/spectral_twins_app.js`, `app/astrodash/infrastructure/explorer/daep_bundle.py`, delete `app/astrodash/data/phase_literature/literature_phases.json`, `app/astrodash/tests/test_spectral_twins_page.py`, `app/astrodash/tests/test_daep_bundle_serving.py`.
- **Approach:**
  1. Remove the `twins_reviewed_literature` view and route, and the `ASTRODASH_TWINS_ENDPOINTS.literature` entry.
  2. Restore main's conditional `literatureUrl` in `spectral_twins`.
  3. Point the JS catalog fetch at `CONFIG.literatureUrl`, with no `no-store` and no cache buster, accepting six-field rows.
  4. Save the committed JSON outside the repo first, as the file U10 uploads.
- **Patterns to follow:** main's `test_catalog_url_is_given_only_when_the_catalog_is_installed`.
- **Test scenarios:**
  - Covers AE6. With no catalog file in the configured directory, the page config has no `literatureUrl`.
  - With the file present, `literatureUrl` is the twins prefix plus `literature/literature_phases.json`.
  - Serving returns the gzip variant to a gzip-accepting client.
  - The removed route returns 404.
- **Verification:** page HTML stays under 100 KB, and no catalog file is tracked.

### U3. Upload matching on main's bundle, model code and settings

- **Goal:** Uploads embed with the published encoders and score against the prepared server latents, with all paths from Settings.
- **Requirements:** R3, R4, R6, R19 (KTD1, KTD2, KTD3, KTD4).
- **Dependencies:** U1.
- **Files:** `app/astrodash/config/settings.py`, `app/astrodash/infrastructure/explorer/daep_bundle.py`, `app/astrodash/daep_inference.py`, `app/astrodash/daep_upload_runtime.py`, `app/astrodash/daep_phase_off.py`, delete `app/TwinsModel_Universal.py`, new `app/astrodash/tests/test_twins_upload.py`.
- **Approach:**
  1. Add per-dataset encoder-path and server-dir Settings fields and `TwinsDataset` attributes (KTD2).
  2. Rewrite model loading around `build_daep`, `torch_load(weights_only=True)` and the phase-off patch (KTD3).
  3. Replace the reference check and index with a memory-mapped reader of the dataset's server latents and index, scored by `latent_distances` (KTD1, KTD4).
  4. Map missing or invalid files to a per-dataset error (R6).
  5. Replace the `print` calls in `daep_phase_off.py` with `logging`.
- **Execution note:** start with a failing test that builds a tiny random-weight encoder through `build_daep`, saves it, and loads it weights-only.
- **Patterns to follow:** `classifiers/latent_classifier.py` (build and load), `classifiers/oned_cnn_classifier.py` (weights-only), `test_daep_bundle.py` (temporary bundle fixtures).
- **Test scenarios:**
  - A tiny checkpoint saved from `build_daep` loads weights-only and embeds a spectrum to the expected latent shape.
  - A checkpoint containing an arbitrary pickled object is refused, not loaded.
  - With a three-row temporary server bundle, an upload equal to row 2's latent ranks row 2 first, using `latent_distances`.
  - Covers AE3. With one dataset's encoder path missing, that dataset returns its error and another dataset still matches.
  - A server index whose `bundle_id` differs from the public bundle's returns that dataset's error.
  - The settings binding guard passes for the new fields.
- **Verification:** no `sys.path` edits, no `os.environ` reads and no hard-coded `/mnt` paths remain in the upload modules.

### U4. Upload limits with a whole-request decompressed budget

- **Goal:** No upload request can exceed the limits in R5, measured on decompressed bytes, before inference runs.
- **Requirements:** R5, R7, R8 (KTD5).
- **Dependencies:** U3.
- **Files:** `app/astrodash/upload_preflight.py`, `app/astrodash/daep_upload_runtime.py`, `app/astrodash/ui_views.py`, `app/astrodash/config/settings.py`, `app/astrodash/tests/test_twins_upload.py`.
- **Approach:**
  1. Move the limit values into Settings fields so U11 can set them without code changes.
  2. Split each upload route into a `csrf_exempt` outer view and a `csrf_protect` inner view (KTD5): the outer view checks `CONTENT_LENGTH` and installs the in-memory capped handler, which enforces the byte and file-count limits while parsing.
  3. Read files and members through one bounded reader with a shared budget, used by both preflight and match.
- **Patterns to follow:** `infrastructure/wiserep/parsing.py` `_read_member_bounded`; Django's documented pattern for changing upload handlers on a CSRF-protected view.
- **Test scenarios:**
  - Covers AE1. A request over the file-count limit returns 413 naming the limit, and the inference stub is never called.
  - Through `Client(enforce_csrf_checks=True)` with a valid token, a request whose declared length is over the limit returns 413 before any upload handler receives data.
  - An accepted upload creates no temporary upload file.
  - A request without a valid CSRF token is still refused with 403.
  - Many small, highly compressible ZIPs whose combined decompressed size exceeds the budget are refused partway, before inference.
  - A ZIP whose header understates a member's size is refused when the streamed bytes cross the budget.
  - ZIP traversal, encrypted, nested and oversized members are each rejected per member, as in #87.
  - A request within all limits reaches inference.
- **Verification:** no upload code path calls `f.read()` or `archive.read()` unbounded.

### U5. One upload at a time per browser

- **Goal:** A browser with an upload running cannot start another, and site-wide uploads stop at the sized ceiling, while different browsers below it still upload at the same time.
- **Requirements:** R18, R20 (KTD6).
- **Dependencies:** U4.
- **Files:** `app/astrodash/ui_views.py`, `app/astrodash/tests/test_twins_upload.py`.
- **Approach:**
  1. Wrap both the preview and match paths in the cache lock keyed on the hashed CSRF cookie (KTD6).
  2. Release it in `finally`.
  3. Return 409 with a wait message while the lock is held.
  4. Then take the site-wide counter (R20); over the ceiling, release the browser lock and return 503 with a busy, retry-shortly message.
  5. Fail open with a warning when the cache errors.
- **Patterns to follow:** `wiserep/client.py` cache wrappers, and `@override_settings(CACHES=LOCMEM_CACHE)` in `test_classify_by_name.py`.
- **Test scenarios:**
  - Covers AE8. With the lock already held for a CSRF cookie, a second upload from a client sharing that cookie and holding no session cookie returns 409, and the lock is still held afterwards.
  - While the lock is held, a preview request from the same browser returns 409.
  - Covers AE2. Two browsers with different CSRF cookies both complete.
  - The cache key contains no raw cookie value.
  - Covers AE9. With the site-wide counter at the ceiling, a new browser's upload returns the busy message, inference is never called, and that browser's lock is released.
  - After uploads finish, the counter returns to zero, including when one fails with an exception.
  - After an upload fails with an exception, the lock is released and the next upload proceeds.
  - With a cache backend that raises, the upload proceeds and a warning is logged.
- **Verification:** the address-posture and session-key guards still pass.

### U6. Count upload searches

- **Goal:** Each completed upload search records one `twins_upload` event, and the report shows them.
- **Requirements:** R13, R14 (KTD8).
- **Dependencies:** U5.
- **Files:** `app/astrodash/core/usage/events.py`, `app/astrodash/infrastructure/usage/line_protocol.py`, `app/astrodash/core/usage/report.py`, `app/astrodash/management/commands/usage_report.py`, `app/astrodash/ui_views.py`, `app/astrodash/templates/astrodash/privacy.html`, `docs/admin/usage-metrics.md`, `app/astrodash/tests/test_usage_twins_events.py`, `app/astrodash/tests/test_usage_report.py`, `app/astrodash/tests/test_usage_line_protocol.py`, `app/astrodash/tests/test_usage_banner_and_privacy.py`.
- **Approach:**
  1. Add the event, its builder and the field types (KTD8).
  2. Call the builder after a successful match only.
  3. Add the event to the report's twins events, and add upload search and spectra counts to the printed paragraph.
  4. Draft the privacy wording for maintainer approval.
- **Patterns to follow:** `record_twins_search` and its tests; `test_upload_search_makes_a_twins_user_but_no_supernova`.
- **Test scenarios:**
  - Covers AE4. A consenting visitor's upload of 3 spectra with 2 matched records one event with dataset, `spectra=3`, `matched=2`, the visitor ID and no file name.
  - Covers AE5. A preview-only request records nothing.
  - A refused or failed upload records nothing.
  - The encoded line includes both integer fields.
  - The report counts the visitor as a twins researcher and counts no supernova, and the command prints the upload counts.
  - The privacy page names upload searches.
- **Verification:** with recording on locally, an upload produces the event in the fake writer.

### U7. Explorer reporting in the static script

- **Goal:** Explorer selections and matched pairs are reported exactly as on main, and uploaded entries never are.
- **Requirements:** R12 (KTD9).
- **Dependencies:** U1.
- **Files:** `app/astrodash/static/astrodash/explorer/spectral_twins_app.js`.
- **Approach:** port `reportSelection`, `reportSelectionIdx` and `reportMatchedPair` and their call sites to the equivalent handlers listed in the research, skipping uploaded keys.
- **Patterns to follow:** main's inline script in `_spectral_twins_app.html` before the merge.
- **Test expectation:** none in CI. The repo has no JavaScript test harness, and the server side is already covered by `SelectionReportTests`. The check is U12's DEV trial: selecting objects records `twins_selection` events, and selecting an uploaded entry records nothing.
- **Verification:** every call site from main has a counterpart, and none fires from refresh or prefetch paths.

### U8. Catalog tool inside the app

- **Goal:** The author's catalog tool ships in the image, edits the data-volume catalog, and is tested in CI.
- **Requirements:** R8, R11 (KTD10).
- **Dependencies:** U2.
- **Files:** move `twins_pipeline/` to `app/twins_pipeline/`, move `tests/test_catalog.py` to `app/astrodash/tests/test_twins_catalog.py`, delete `TWINS_PIPELINE_README.md` and fold its instructions into `docs/admin/updating-data-files.md`.
- **Approach:** keep the author's commands and catalog logic, and change only the default paths and imports.
- **Patterns to follow:** `app/wiserep_scrape/` and `test_wiserep_scrape.py`.
- **Test scenarios:**
  - The author's existing catalog tests pass from the new location.
  - Validate rejects a row with fewer than six fields.
  - An export-then-update round trip with no edits reproduces the input.
- **Verification:** CI discovers and runs the catalog tests.

### U9. Cleanup, dependency pin and docs

- **Goal:** Nothing from #87 that cannot run in the cluster remains, and the operator docs match the new data.
- **Requirements:** R4, R9 (KTD11).
- **Dependencies:** U2, U6, U7, U8.
- **Files:** delete `docker/docker-compose.daep.yaml`; modify `app/requirements.txt`, `docs/admin/updating-data-files.md`, `docs/plans/2026-11-10-0559-feat-pr81-twins-viewer-readiness-plan.md`.
- **Approach:**
  1. Pin `specutils`.
  2. Revert #87's `phase_literature` renames in the docs and the #81 plan.
  3. Document the six-field catalog, the per-dataset encoder and server paths, and publishing them with `prepare_twins_bundle --encoder`.
- **Test expectation:** none -- dependency pin and documentation. The image build and the suite are the check.
- **Verification:** `black` passes on new files and on changed files that were black-clean on main.

### U10. Publish the data and refresh the manifest

- **Goal:** Every file uploads need is in the bucket and listed in the manifest.
- **Requirements:** R3, R4, R9.
- **Dependencies:** U9 and the author's run directories.
- **Files:** `app/entrypoints/astrodash-data.json`.
- **Approach:**
  1. Check each delivered checkpoint loads weights-only.
  2. For Observer-Frame and Multi-Object, assemble a source directory from the deployed public bundle's `data_meta.json` and `data_spectra.bin` (from the bucket) plus the delivered `latent_raw_z_best.npz`, and run `prepare_twins_bundle --encoder` on it. A `bundle_id` that differs from the deployed descriptor's, or a failed precomputed-twins check, is a stop condition.
  3. Self-match check, a stop condition: for each dataset, run spectrum files of a few objects already in that dataset through the full upload path. Each must rank itself first, and its top neighbors must agree with the bundle's precomputed twins for that row.
  4. Hand the maintainer exact `mc cp` commands for the two encoders, the two server directories, and the reviewed catalog with its gzip copy.
  5. After the upload, regenerate the manifest and confirm the new paths sit beside the unchanged existing entries.
- **Test expectation:** none -- data. The check is the manifest diff and a local data initialization that downloads the new files.
- **Verification:** the manifest lists every new file, and the dev stack's initialization installs them.

### U11. Measure and set limits and PROD sizing

- **Goal:** The limits and PROD's pod size are measured values that meet R5 and R17.
- **Requirements:** R5, R17 (KTD12).
- **Dependencies:** U10.
- **Files:** `app/astrodash/config/settings.py` (limit defaults).
- **Approach:**
  1. Run the dev image with all three datasets installed, held to candidate CPU and memory limits, starting at PROD's current 500m and 1536Mi.
  2. Measure the steady memory per worker with models loaded, and the time of an upload at the candidate limits, alone and with two running, and whether the chart's readiness and liveness probes still answer within their timeouts while uploads run at the ceiling.
  3. Pick the limits, worker count and pod limits so two uploads at the limit finish within the completion target and a third worker serves pages.
- **Test expectation:** none -- measurement. The record goes into the gitops MR description.
- **Verification:** the chosen numbers reproduce AE7 in the constrained container.

### U12. Hand off the branch and trial on DEV

- **Goal:** #87 carries all the fixes, and DEV runs them under PROD's planned limits.
- **Requirements:** R1, R2, R14, R17.
- **Dependencies:** U11.
- **Files (gitops):** `apps/astrodash/values-dev.yaml`.
- **Approach:**
  1. Draft the #87 comment explaining the added commits, including the matching change; the maintainer posts it before pushing.
  2. Give the maintainer the push command for `hnemeh:wiserep-twins-update` and the DEV tag.
  3. Open a gitops MR setting DEV's image and U11's limits, with the render diff.
  4. After deploy, run the DEV checks: uploads in all three datasets, one known object per dataset ranking itself first, AE7 and AE8 by hand, U7's reporting, the events in `usage_report`, and the catalog loading gzipped.
- **Test expectation:** none -- deployment. The DEV checks above are the test.
- **Verification:** the comment is on #87 before the push, every DEV check passes, and the maintainer approves the privacy wording.

### U13. PROD

- **Goal:** PROD runs #87 with uploads, sized per U11.
- **Requirements:** R3, R17, success criteria.
- **Dependencies:** U12, #87 merged, release tag built.
- **Files (gitops):** `apps/astrodash/values-prod.yaml`.
- **Approach:** open one gitops MR setting PROD's image tag, the `web:` block and `OMP_NUM_THREADS`, with the render diff and U11's measurements.
- **Test expectation:** none -- deployment. Verified by the success criteria.
- **Verification:** the footer shows the release, an upload returns twins in all three datasets, and `usage_report` shows the upload search.

---

## Verification Contract

- **Suite:** run `python manage.py test astrodash.tests users.tests` inside the dev container through `docker compose ... exec`. `run/astrodash.test.sh` is broken. `test_committed_signing_key_refuses_to_mint` is a known local-only failure.
- **CI:** the GitHub Actions test workflow is green on #87 after the push. "No checks reported" counts as red.
- **Guards inside the suite:** dispatch posture, address posture, settings binding, model-type literals, version literals, and the session-key rule.
- **Formatting:** `black` on new files, and on changed files that are black-clean on main. `ui_views.py`, `views.py` and the two settings modules are not black-clean and are not reformatted.
- **Gitops:** `helm template` of `apps/astrodash` with DEV and with PROD values, with the diff in each MR description; the project has no pipeline.
- **Deployment:** U12's DEV checks and U13's PROD checks.

## Definition of Done

- U1 to U11 are committed on the local branch, the suite and guards pass, and the author's two commits are unchanged.
- No `sys.path` edits, `/mnt/daep-models` paths, committed catalog, root-level tool or test, or `docker-compose.daep.yaml` remains.
- The manifest lists the new encoders, server directories and catalog.
- The #87 comment, push command and DEV tag have been handed to the maintainer, and the DEV MR is open.
- After DEV passes and the privacy wording is approved, the PROD MR is open with U11's numbers.
- After the maintainer merges the PROD MR, U13's checks and the Success Criteria pass on PROD.
- Code from abandoned approaches is removed from the diff.
