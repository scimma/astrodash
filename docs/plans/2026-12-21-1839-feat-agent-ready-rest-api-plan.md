---
title: Agent-Ready REST API - Plan
type: feat
date: 2026-12-21
topic: agent-ready-rest-api
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# Agent-Ready REST API - Plan

## Goal Capsule

- **Objective:** An astronomer's agent, given nothing but AstroDash's OpenAPI document, can classify real spectra over the REST API on DEV and PROD and correctly report how much to trust each answer. That covers a public spectrum by name, a private spectrum it holds, and a batch of spectra. This plan covers the REST API area of the Agent surfaces track only; the MCP server, sign-in, and Blast integration are not active scope (see How This Work Fits Together).
- **Means:** Reopen anonymous classification behind working limits, make the agent-facing and reference-data routes follow the shared agent response contract with tests and an accurate spec, and add off-request batch. This pass plans steps 1 and 2 of the Delivery Sequence (KTD1-KTD17); steps 3 and 4 are planned in a later pass.
- **Product authority:** The Product Contract is authoritative for behavior. `ce-plan` decides mechanism within it.
- **Execution profile:** Three changes in three repositories: the contract spec in the new `scimma/agent-response-contract` repository (PR1), the reopen-and-harden change in `scimma/astrodash` (PR2), and the chart change in the gitops repository (PR3). The maintainer merges each one, cuts the tags, and runs the steps in Rollout.
- **Stop conditions:** Stop and ask when the tagged contract differs from KTD2 in a way that changes a unit's refusal shape, when a guard test can pass only by weakening the guard, or when evidence shows a settled decision cannot work.
- **Open blockers:** PR1 cannot open until the maintainer creates the `scimma/agent-response-contract` repository (see Outstanding Questions).

---

## Product Contract

### Summary

AstroDash's REST API becomes something an agent can use with nothing to install. Classification and redshift reopen to anonymous callers behind a rate limit and a concurrency cap. Agents can send spectra as JSON, and every answer carries calibration status, caveats, refusals and provenance under the contract shared with Crossmatch and SELDON. Batches run off the request thread, an OpenAPI document checked by tests describes all of it, and no submitted spectrum is kept once its answer is delivered.

This pass plans the first two delivery steps. The contract is written as a spec in its own repository. Classify and redshift then reopen behind a per-caller rate limit, a concurrency cap and byte caps, with no upload stored on any path and each deployment serving its own OpenAPI document.

### Problem Frame

No one can classify a spectrum through the REST API today. Since 2026-03-20 (commit `b869c21`), `ASTRODASH_API_WRITES_ENABLED` has defaulted to off "until IAM is implemented" (`app/astrodash/views.py:36-38`). The gitops repo never sets it, so `/process`, `/estimate-redshift` and `/batch-process` return 403 on DEV and PROD. Only the read-only GET routes work.

Lifting the flag alone would not be safe or useful. No rate limiter runs: the documented 600 requests per minute comes from unwired middleware. Batch has no file or byte cap and classifies in the web request thread. `/process` stores every spectrum it receives, and the upload reader behind the API, batch and web UI paths writes each uploaded spectrum to the data volume. An MCP client can pass only JSON, but the API accepts spectra only as a multipart file or a public object name. Responses carry no calibration status, caveats, refusal codes or provenance, so an agent cannot tell a confident answer from an uncalibrated one. Error shapes also differ (`{"detail": ...}` against `{"error": ...}`). Only `/process` and batch have path-level tests, and nothing checks the hand-written `docs/api/openapi.json` against the routes.

The strategy names the primary user as an astronomer triaging alerts through an agent, and says Agent surfaces wins by default when it competes with Web experience. The Dec 17 SCiMMA roadmap planned an AstroDash MCP server that "wraps `/process`" in Phase 1, but in deployment it would wrap a 403. Crossmatch shows the pattern that worked there: an agent-ready API core first, with the MCP server as a thin projection over it.

### Actors

- A1. Astronomer triaging a night's alerts, the primary user, working through an agent.
- A2. The astronomer's agent: reads the OpenAPI document, sends spectra, and reports conclusions to A1 without A4's help.
- A3. Researcher using the web UI, the secondary user, whose classifications must not slow down when agents arrive.
- A4. Maintainer: sets limits, deploys, and runs the readiness test.
- A5. Crossmatch and SELDON, the sibling SCiMMA services that share the agent response contract.

### Key Decisions

- **REST first, and the MCP server starts only after all of this plan ships, batch included.** Orders the Delivery Sequence. (session-settled: user-directed -- chosen over starting MCP after the contract step while batch proceeds in parallel, and over starting MCP once classification reopens: no external deadline constrains AstroDash, so the MCP wrapper is built once, over a complete and settled API.)
- **Classification and redshift reopen without sign-in; model management waits for sign-in.** Governs R3, R4. (session-settled: user-approved -- chosen over putting all classification behind OAuth through SCiMMA Accounts, and over reopening everything with rate limits: the web UI already classifies anonymously, an agent gets zero-install now, and the operations that change stored state for everyone stay closed.)
- **Classification reopens only once its protections are in place.** Governs R3; the order is Delivery Sequence step 2. An unlimited, CPU-bound, anonymous endpoint would let one agent stall the web UI (A3).
- **Off-request batch is part of this plan.** Governs R17-R22. (session-settled: user-directed -- chosen over reopening synchronous batch with a small cap, and over leaving batch closed until separate work: an agent's batch is a primary use, and the track's separate batch item folds into this plan.)
- **Agents send spectra as inline JSON arrays; AstroDash does not fetch URLs.** Governs R7, R8. (session-settled: user-approved -- chosen over also fetching a caller-supplied URL, which makes AstroDash fetch arbitrary addresses for anonymous callers, and over adding no input, which would leave private spectra with no path through MCP.)
- **The shared agent response contract is written first, and AstroDash follows it.** Governs R1, R2, R12-R14. (session-settled: user-approved -- chosen over AstroDash defining its own contract to be reconciled later, and over keeping REST plain and applying the contract only in MCP: a third dialect would need reconciling, and REST agents would get no caveats or refusals.)
- **The contract covers the agent core plus the reference-data routes.** Governs R15. (session-settled: user-directed -- chosen over the agent core only, and over every route including model management: an agent can then fetch a matching template or line list to explain a classification, without pulling sign-in into this plan.)
- **Keep nothing past the answer.** Governs R9-R11. (session-settled: user-approved -- chosen over keeping API spectra for a stated period, and over keeping everything as `/process` does today: astronomers can send unpublished follow-up spectra safely, and AstroDash holds no ownerless data.)
- **Uploads stop being stored on the web UI path too. The copies already stored are reported, and nothing is deleted in this plan.** Governs R9. (session-settled: user-directed -- chosen over deleting the stored copies as part of the rollout, and over fixing the API paths only: both paths share one upload reader, and whether older uploads are worth keeping is decided separately, with the report in hand.)
- **The rate limiter may hold a keyed hash of a caller's network address for the limit window.** Governs R5, R28. (session-settled: user-approved -- chosen over limiting at the ingress, which keeps the address out of the app but answers with the ingress's plain 429 instead of a contract refusal, and over no per-caller limit, which lets one caller use up everyone's allowance: the privacy page is updated to describe this one use.)
- **Contract responses drop the `reliable` flags.** Governs R29. (session-settled: user-directed -- chosen over recasting them as named model heuristics with their rule stated, and over keeping them with a caveat: a flag that says reliable next to a probability that says uncalibrated invites an agent to report the wrong one.)
- **The classification POST routes change in place under `/api/v1/`; the GET routes change only by adding fields.** Governs R16. No outside client has been able to call the POST routes since 2026-03-20, so their response shape has no consumers to break. Step 2 reopens them before step 3 changes their shape, so their success responses are documented as provisional in between (see Delivery Sequence). The GET routes have been open throughout.
- **No model reports calibrated probabilities yet, and responses say so.** Governs R12. Calibration is measured by the Model library and evaluation track. Until a model has a measurement, its answers say they are uncalibrated rather than leave the field out.

### Requirements

**Shared agent response contract**

- R1. AstroDash's agent-facing responses follow a written agent response contract shared with Crossmatch and SELDON. That contract is written, from what Crossmatch and SELDON already do, before AstroDash's responses change.
- R2. AstroDash's spectrum-specific needs, such as calibration status and model identity and version, are added to the shared contract rather than kept as an AstroDash-only extension.

**Access and protection**

- R3. An anonymous caller can classify a spectrum and estimate its redshift over the REST API on DEV and PROD.
- R4. Model upload, update and delete stay unavailable over the REST API until sign-in ships, and a call to them returns a contract refusal that says sign-in is required.
- R5. A rate limit applies to each caller across the API's classification, redshift and batch routes, and the limits are documented in the OpenAPI document.
- R6. A concurrency cap stops API classification from taking the capacity the web UI needs. A caller over a limit or the cap gets a contract refusal that says when to retry.
- R28. The rate limiter reads a caller's network address only through the one function that reads it today, holds only a keyed hash of it for the length of the limit window, and never logs it. The privacy page and that function's documentation describe this use before R3 ships.

**Spectrum input and retention**

- R7. A caller can send a spectrum as wavelength and flux arrays, with optional flux errors, in a JSON body, up to a documented size cap.
- R8. The existing multipart file and public object-name inputs keep working on the reopened routes.
- R25. Every spectrum input has a documented size cap in bytes: an inline body, a multipart file, each spectrum in a batch, and a batch as a whole, counting any archive at its unpacked size. An input over a cap gets a contract refusal before its contents are parsed.
- R9. A spectrum submitted to the API is not stored after its answer is returned. No copy remains in the database, on the data volume or in a backup, and no usage event or log line carries its wavelength, flux or error values, including through the recorded request parameters. A spectrum fetched by public object name is not a submitted spectrum (see Dependencies / Assumptions). Spectra uploaded through the web UI stop being stored in the same change, because both paths share the upload reader. The web page's copy for re-running a classification is held only in the in-memory cache, for a documented short time.
- R10. Batch inputs and results are deleted when collected or at a documented expiry, whichever comes first, and are never copied into a backup.
- R11. The API documentation states the retention policy of R9 and R10 where a caller deciding whether to send unpublished data will see it. The statement also says what the usage record keeps for each call (the file name, the object name and the submitted settings) and for how long.

**Response contract**

- R12. Every classification states whether its probability is calibrated, and says plainly that it is uncalibrated when the model has no calibration measurement.
- R13. Every response on a contract route carries the shared contract's caveats and provenance: the AstroDash version on every response, and model identity and version and the input's source on the responses that have them.
- R14. Every refusal and error on a contract route uses one shared-contract shape, with a machine-readable code and a reason a person can read. The refusal of R4 uses this shape too, although the model-management routes are not contract routes.
- R15. The contract routes are classify, redshift, batch, model list, model info, template spectrum, template statistics, the four line-list routes, and analysis options.
- R16. Changes to the GET contract routes are additive, so an existing caller of a GET route keeps working unchanged.
- R29. A classification on a contract route carries no `reliable` or `reliable_matches` flag, and no other trust label derived from an uncalibrated probability.

**Off-request batch**

- R17. A caller can submit a batch of spectra and collect the results later, and the submitting request returns before classification finishes.
- R18. A batch is collected with an unguessable ticket returned at submission, with no sign-in. The ticket is handled as a credential and is never written to a log.
- R19. A caller can see whether a batch is queued, running, done or expired before collecting it.
- R20. A batch has a documented maximum number of spectra per submission.
- R21. A malformed or unclassifiable spectrum fails only its own entry, and every submitted spectrum is reported as exactly one result.
- R22. Batch classifications are recorded in usage metrics with the API surface, even though they finish after the submitting request.
- R26. A caller has a documented maximum of outstanding batch spectra (queued, running or uncollected), and the service has a documented bound on total queued batch work. A submission over either gets a contract refusal that says when to retry.

**Spec and tests**

- R23. The OpenAPI document describes every contract route, its inputs, limits and response shapes, and the test suite fails when the document and the routes disagree.
- R24. Each contract route has path-level tests covering success and refusal, and the routes under the rate limit of R5 also have tests covering over-limit behavior.
- R27. Each deployment serves its own OpenAPI document, without sign-in, at a stable URL, and the document describes the routes of the build that is running. The document ships in the app image, so the check of R23 runs in CI instead of being skipped.

### Key Flows

- F1. Classify one private spectrum
  - **Trigger:** A2 holds a follow-up spectrum A1 took last night.
  - **Actors:** A2
  - **Steps:** A2 reads the OpenAPI document, sends the wavelength and flux arrays to classify, and receives the classification with calibration status, caveats and provenance. AstroDash keeps no copy.
  - **Outcome:** A2 reports the class to A1 and says the probability is uncalibrated.
  - **Covered by:** R3, R7, R9, R12, R13
- F2. Classify a batch
  - **Trigger:** A2 has a night's shortlist of spectra.
  - **Actors:** A2
  - **Steps:** A2 submits the batch and gets a ticket. It checks status until done, collects results with one entry per spectrum, and the inputs and results are deleted.
  - **Outcome:** A2 reports per-object classes; failed entries are named, not dropped.
  - **Covered by:** R10, R17-R21
- F3. Hitting a limit
  - **Trigger:** A2 sends requests faster than its rate limit.
  - **Actors:** A2, A3
  - **Steps:** AstroDash refuses the excess with a contract refusal and a retry time. A3's web classifications keep their usual speed.
  - **Outcome:** A2 waits and retries instead of reporting a failure as a result.
  - **Covered by:** R5, R6, R14

### Acceptance Examples

- AE1. **Covers R5, R6, R14.** Given a caller already at its rate limit, when it sends another classification, then it gets a contract refusal with a machine-readable code and a retry time, and no classification runs.
- AE2. **Covers R4, R14.** Given no sign-in exists, when a caller posts to model upload, then it gets a contract refusal saying sign-in is required, in the same shape as every other refusal.
- AE3. **Covers R21.** Given a batch of ten spectra where one has mismatched wavelength and flux lengths, when the batch completes, then nine entries carry classifications and the tenth carries a refusal naming the problem.
- AE4. **Covers R10, R19.** Given a batch already collected or past its expiry, when the caller checks its ticket, then the status says expired, which is distinguishable from a ticket AstroDash never issued.
- AE5. **Covers R12.** Given a model with no calibration measurement, when it classifies a spectrum, then the response says the probability is uncalibrated; it does not omit the field.
- AE6. **Covers R16.** Given a caller that reads the model list today, when this plan ships, then its existing fields are unchanged and only new fields appear.

### Success Criteria

- The readiness test passes on DEV, and it gates the start of MCP work. A fresh agent with no repo access and only the URL where DEV serves its OpenAPI document (R27): classifies a public spectrum by name, a private spectrum sent inline, and a small batch through submit and collect; reports one refusal correctly; and says that a result is uncalibrated, all without help from A4.

---

### Delivery Sequence

AstroDash has no external deadline, so the order matters and the dates do not. Each step ships to DEV, then PROD, on its own.

1. **Shared agent response contract** (R1, R2). Written across the three services. The roadmap budgets about half a day.
2. **Reopen and harden** (R3-R6, R8, R9, R12, R25, R27-R29, and R14 and R24 for the reopened routes). R3 ships only after R5, R6, R9, R25, R28 and R24 hold for the reopened routes, with their refusals already in the shared shape of R14 and their limits in the OpenAPI document that each deployment serves (R27). The reopened routes never return the `reliable` flags (R29), and every classification they return says its probability is uncalibrated (R12). The batch route stays closed until step 4. Until step 3 ships, the OpenAPI document and the API docs mark the success responses of the reopened routes as provisional.
3. **Agent-ready contract** (R7, R11, R13-R16, R23, R24 for every contract route). Inline JSON spectra, the response and refusal contract across all contract routes, and an accurate, tested spec.
4. **Off-request batch** (R10, R17-R22, R26). The largest step.

The single-spectrum parts of the readiness test (a spectrum by name, a spectrum sent inline, one refusal, and the uncalibrated statement) run on DEV at the end of step 3, and what they find is fixed before step 4 starts. The full readiness test (Success Criteria) runs after step 4, and its pass is the start signal for the MCP plan.

---

<!-- ce-section: work-relationships -->
### How This Work Fits Together

This plan covers the REST API area of the Agent surfaces track. The breakdown below is the current understanding, not a committed roadmap.

- MCP server
  - Depends on this plan: it starts after the readiness test passes, and its tools project this plan's contract routes.
  - Still to decide: per-conversation rate limits, as Crossmatch uses for chat-provider traffic arriving from one address range.
- Shared agent response contract
  - Enables R12-R14 here and Crossmatch's and SELDON's agent tools; written as step 1, in its own repository (KTD1).
- Sign-in for heavier tools
  - Can proceed independently of this plan; reopening model upload, update and delete depends on it.
  - Shares the refusal shape of R14 for "sign-in required".
- Per-client identity for agents
  - Still to decide; the strategy's "returning callers" metric needs it, and per-IP limits here do not supply it.
- Uploads stored before this change
  - Step 2 adds a report of what is stored (KTD15) and deletes nothing. Whether to delete any of it is a separate decision for the maintainer, outside this plan.
- Blast and other integrations
  - Can proceed independently; a consumer of the contract routes.
- The Dec 17 SCiMMA roadmap places the AstroDash MCP server in Phase 1 (mid-January) and needs revising to this sequence.

### Scope Boundaries

- The MCP server, which is a separate plan after this one.
- Sign-in, and reopening model upload, update and delete.
- Per-client agent identity and per-conversation limits.
- Fetching spectra from a caller-supplied URL.
- Changes to the web UI's classify, batch or twins flows, apart from uploads no longer being stored (R9).
- Models-by-owner and any route not listed in R15, which keep working as they do today, apart from the refusal of R4 on model upload, update and delete.
- A `/api/v2/`.
- Measuring calibration, which belongs to the Model library and evaluation track.
- Finding new public spectra without an upload, which belongs to the Spectrum intake track.

#### Deferred to Follow-Up Work

- Implementation units for step 3 (agent-ready contract) and step 4 (off-request batch). Step 3's units can be planned once the contract is tagged, because its field names come from the contract. Step 4's are best planned after the unmerged gated-model branch lands, because that branch changes files step 4 builds on; the maintainer decides when.
- Raising the PROD web pod's CPU limit so a web classification keeps its speed while an API one runs (see Risks).
- Deciding whether to delete the uploads stored before this change, and their backup copies, once the report of KTD15 has been read. Until then they stay where they are.
- A scheduled `clearsessions`, so expired session rows stop accumulating. On 2026-12-21 DEV held about 120,000 session rows and PROD about 165,000, nearly all of them tiny.
- Removing the unused rate-limit and request-size settings that only the unwired Starlette middleware reads.

#### Considered and not built

- A token-bucket limiter in a Redis script. It gives an exact retry time but needs a raw Redis client and cannot run on the in-memory test cache; the counter of KTD6 is accurate to the second. Revisit if callers report retry times that are wrong.
- A sliding-window counter. It smooths the burst at a minute boundary but keeps a caller's hash for two windows, which R28 does not allow. The concurrency cap already bounds what a boundary burst can do.
- Rotating the hash key daily. Counters live one minute and Redis holds nothing on disk, so there is nothing to link across days, and rotation would hand every caller a fresh allowance at midnight.
- Listing model ids in the served document from the registry. How an agent learns the classifiers is a step 3 question.
- A per-process fallback limiter for when the store is down. Refusing (KTD7) is simpler and cannot be bypassed by spreading requests across workers.
- Problem-details media type and the draft `RateLimit` headers. Neither sibling uses them, and R1 says the contract is written from what they already do.
- A per-caller concurrency limit. The rate limit and the site-wide cap already bound one caller; add it if one caller is seen holding the only slot continuously.

### Dependencies / Assumptions

- The shared agent response contract (R1) needs agreement across Crossmatch, SELDON and AstroDash, all led by the maintainer.
- Spectra fetched by public object name from WISeREP are public data, and the existing by-name cache (`app/astrodash/domain/services/spectrum_service.py:502`) may keep them. R9 covers submitted spectra.
- The upload reader (`FileSpectrumRepository.get_from_file` in `app/astrodash/infrastructure/storage/file_spectrum_repository.py`) saves every parsed upload under `spectra/` on the data volume, and the nightly backup archives that directory. The API, batch and web UI paths all read uploads through it, so R9 needs a reader that does not store, not only the removal of the `save_spectrum` call in `/process`. `_TransientFileReader` in `app/astrodash/infrastructure/storage/wiserep_spectrum_repository.py` is the existing variant that does not store.
- Uploads are stored in two more places. `/process` writes an `astrodash_spectra` row for each upload. The web classify page keeps the uploaded file and the processed arrays in the session, which is a Postgres row that nothing clears and that the nightly dump includes. No production code reads the stored files or the upload rows back.
- What the two clusters held on 2026-12-21, counted read-only. Under `spectra/`: the 779 files the data manifest ships, plus 138 other files on DEV (5 MB, written March to December 2026) and 196 on PROD (20 MB, March to December 2026). In `astrodash_spectra`: 36 rows with no source id on each cluster, the same 36, all created in August 2025, before either deployment. In sessions: 32 rows over 20 KB on DEV and 73 on PROD, the size at which a row is likely to hold an uploaded file.
- Usage events are written on Django's `request_finished` signal from a per-request buffer (`app/astrodash/core/usage/events.py`), so R22 needs a recording path that does not depend on the submitting request. Each API classification's event keeps the file name, the object name and the whole submitted `params` object as one string (`api_parameter_fields`), so inline arrays have to stay out of what is recorded (R9).
- Off-request work must go through `app/astrodash/infrastructure/db_threads.py`, which `tests/test_dispatch_posture.py` enforces.
- A visitor's network address is read in one function (`app/astrodash/core/usage/client_address.py`), only for a visitor who accepted identification, and is never stored or logged. `tests/test_usage_address_posture.py` enforces the single read point, and the privacy page states the commitment. R28 extends that commitment to one more use, the rate limiter's keyed hash, and the limiter calls the same function.
- The REST API refuses a credential-gated model with the same response as an unknown model, so it cannot be used to list unreleased models (`_resolve_model_type` in `app/astrodash/views.py`). The refusal codes of R14 and the provenance of R13 have to keep the two indistinguishable.
- PROD's web pod has a 1-CPU limit and three synchronous gunicorn workers; DEV's has a 6-CPU limit. The concurrency cap (R6) is sized for PROD, and a pass on DEV does not show that F3 holds there.

### Outstanding Questions

**Gates on the work**

- The maintainer creates the public `scimma/agent-response-contract` repository with an initial commit, so the machine account can fork it and open PR1.
- How step 2 reaches DEV. DEV runs a hand-built image of an unmerged branch. A CI-built DEV tag cut from `main` replaces it; a hand-built image carrying both lines keeps it, but that branch has its own session writes in the classify flow, so the no-stored-upload checks of Rollout may need reconciling on such an image. The maintainer decides at deploy time.
- What the privacy page says about uploads stored before this change, while the decision on deleting them is open. U11 states what the code does from the change onward; the maintainer supplies the sentence about earlier uploads.
- PROD is switched on only after a classification has been timed on DEV for each model, because the PROD limit values of KTD6 and KTD8 are set from that measurement.

**Deferred to Implementation**

- The final list of refusal codes, taken from the tagged spec.
- Whether the capped upload handler is shared with the twins module or written beside it, once the two are compared in code.

**Deferred to the step 3 and step 4 planning pass**

- How the model list (a bare JSON array) and the full line list (an object keyed by element name) carry the caveats and provenance of R13 while R16 keeps them additive. The contract treats such a shape as outside it until a conformant route exists (KTD2).
- How an agent learns which built-in classifiers exist. The model list and model info routes cover only user-uploaded models. A built-in model's version can come from the data manifest that ships in the image, which records a version for every weights file.
- Whether inline arrays work for an agent that cannot run code and has to write every value as tool-call output (a 1,000-row spectrum is roughly 10,000 to 20,000 output tokens). A probe before step 3 fixes the inline shape would say whether the MCP server needs another input path.
- The inline size cap of R7, the batch maximum, the outstanding-batch bounds of R26, and the batch expiry.
- Where batch work executes. KTD16 fixes only where its state may live.
- Whether collecting a batch deletes its results at once (R10 as written) or leaves them collectable for a short time, so a lost response does not lose the batch. This changes R10 and AE4 and needs the maintainer.
- How long the rate limiter's hash is held once R26 counts a caller's outstanding batches, which outlasts "the limit window" of R28.
- Whether redshift accepts a spectrum by name or inline, as classify does.
- What the closed batch route answers between steps, what its status polls cost against R5, and what happens to the old synchronous path.

### Sources / Research

- Grounding dossier: `docs/grounding/agent-surfaces-rest-api.md` (routes, gates, response shapes, tests, rate limiter, batch behavior).
- Write gate: `app/astrodash/views.py:36-51`; spectrum persistence in `/process`: `app/astrodash/views.py:268-271`; batch concurrency: `app/astrodash/domain/services/batch_processing_service.py:187`.
- Upload persistence: `app/astrodash/infrastructure/storage/file_spectrum_repository.py` (`get_from_file` saves each parsed upload). Backup scope: `../astrodash-k8s-gitops/apps/astrodash/templates/cronjob-backup.yaml`. Privacy page: `app/astrodash/templates/astrodash/privacy.html`.
- Unwired limiter: `app/astrodash/core/middleware.py:58`, absent from `MIDDLEWARE` in `app/astrodash_project/settings.py:97-112`.
- Strategy: `STRATEGY.md` (Agent surfaces track; key metrics by surface).
- Precedent in `scimma/crossmatch-service`: `docs/plans/2026-09-28-0914-feat-agent-ready-api-core-plan.md` (API core before MCP; one shared response contract; OpenAPI on day one) and `docs/plans/2026-10-05-0831-feat-mcp-chat-connector-plan.md` (question-shaped tools as a pure projection of the API; per-conversation limits).
- "Roadmap: SCiMMA tools for SkAI agents" (Dec 17, 2026; the maintainer's planning notes, not in this repo): Phase 1 items 2 (AstroDash MCP server) and 4 (shared tool contract, now the agent response contract), Phase 2 item 7 (sign-in).
- Sibling contracts: `scimma/crossmatch-service` `crossmatch/api/contract.py` and `crossmatch/api/errors.py` (flat error body, fixed codes); `scimma/seldon-service` `packages/seldon-model-contract/SPEC.md` (a written, versioned spec with caveat codes) and `app/seldon/api/guard.py`.
- Limit patterns to copy: `app/astrodash/twins_upload_limits.py` (declared-length check, capped in-memory upload handler, slot leases) and Crossmatch's `crossmatch/chat_mcp/limits.py` (sliding-window counter on the cache's atomic operations, tested on an in-memory cache with a frozen clock).
- Session copy of uploads: `app/astrodash/ui_views.py` (`classify_uploaded_file`, `classify_processed`). Data manifest with a version per weights file: `app/entrypoints/astrodash-data.json`.
- Release flow the rollout follows: `docs/solutions/workflow-issues/astrodash-tag-driven-release-and-deploy-flow.md`.
- Related plans here: `docs/plans/2026-10-07-0614-feat-spectrum-by-name-wiserep-plan.md` (deferred enabling the write routes), `docs/plans/2026-11-20-0725-feat-usage-metrics-influxdb-plan.md`.

---

## Planning Contract

**Product Contract preservation:** changed, each confirmed with the maintainer. The Delivery Sequence moves R27 (served OpenAPI document), R29 (no `reliable` flags) and R12 (the uncalibrated statement, for the reopened routes) from step 3 to step 2. R9 gains the clause on the web page's re-run copy. Dependencies now names three stores of uploads and what each cluster held. The Key Decision on web uploads no longer deletes the stored copies; it reports them. Outstanding Questions is resolved in place. No R, A, F or AE identifier changed.

### Key Technical Decisions

- KTD1. **The contract is a Markdown spec in a new public repository, `scimma/agent-response-contract`, cited by tag.** (session-settled: user-approved -- chosen over a spec inside the AstroDash or Crossmatch repository, and over a shared Python package: a neutral home all three services cite, with nothing to install.) Each service keeps its own conformance tests. AstroDash names the tag it follows in one constant and reports it as `contract_version`. Governs R1, R2.
- KTD2. **Where the siblings differ, the spec draft takes the positions in the table below.** The maintainer's review of PR1 is the gate; the tagged spec overrides this table.
- KTD3. **Contract code lives in a new `app/astrodash/api/` package.** It holds the codes and error renderer, the request guard, the response projection, and the OpenAPI document with its view. The views stay in `app/astrodash/views.py`, which the configuration-error middleware matches by module.
- KTD4. **One switch, `ASTRODASH_API_CLASSIFICATION_ENABLED`, opens classify and redshift, and it defaults to off.** It is a field on the pydantic `Settings` class. A values change reaches a pod only when the pod restarts, so the chart recreates the web pod whenever its config changes (U13); with that, turning the switch off in the gitops values is the kill switch. It reads as off while `SECRET_KEY` is the committed fallback, as `core/gate_config.py` already treats that key, because KTD6 keys its hash from it. It replaces `ASTRODASH_API_WRITES_ENABLED`. Model upload, update and delete always refuse with `sign_in_required`, and batch refuses with `not_available` until step 4. Governs R3, R4.
- KTD5. **One guard runs the checks in a fixed order before any body is parsed:** switch, declared length, rate-limit check, concurrency slots, then the view, with the slots released when the view ends. The caller's allowance is spent only once the slots are held, so a refusal at any check spends none of it and never reaches a classifier (AE1).
- KTD6. **The rate limit is a per-minute counter on the Django cache's atomic operations.** The key is an HMAC of the caller's address, with IPv6 reduced to its /64, under a key derived from `SECRET_KEY`, so a stored key cannot be reversed without the secret. `SECRET_KEY` is the source because the consent signer already derives from it and both clusters hold it sealed; rotating it only resets the counters. A counter expires when its minute ends, so the hash is held for one limit window. Classify and redshift share one allowance, and the retry time is the seconds until the minute ends. The placeholder value is 20 requests a minute. Governs R5, R28.
- KTD7. **When the limiter's store is unreachable or cannot take a write, classify and redshift refuse with `service_unavailable` and a retry time.** The cache gets one-second connect and socket timeouts so an unreachable store raises instead of hanging a worker. This departs from the twins gate, which lets work through, because no ingress limit sits behind AstroDash. A profile without Redis refuses API classification; tests use the in-memory cache, as existing cache tests do. Governs R5, R6.
- KTD8. **An API classification holds two leases: one of the API's own slots and one from the site-wide pool the twins gate uses.** Heavy work can then never occupy more workers than the twins cap allows, which leaves one for the web UI and the probes. The API cap's placeholder value is 1. A lease covers the whole request, including a by-name fetch, and expires just after the gunicorn timeout so a killed worker frees it. A caller refused for capacity gets `busy` with a configured retry time. Governs R6.
- KTD9. **Multipart input on the reopened routes is capped per request before parsing and again as bytes arrive.** The declared length is checked first, and a capped in-memory upload handler stops a body that exceeds it, following `app/astrodash/twins_upload_limits.py`. The placeholder cap is 4 MB. A request with no declared length is refused. A FITS upload is also checked for its declared decoded size before any data is read, with the check the twins path already has, because a small tile-compressed file can expand to gigabytes. The inline cap of R7 arrives with inline input in step 3. Governs R25.
- KTD10. **The upload readers stop storing at the root.** The five readers in `FileSpectrumRepository` return the parsed spectrum without saving, the repository no longer creates `spectra/`, and `/process` no longer writes a database row. `_TransientFileReader` is removed, since the plain reader now behaves as it did. This was chosen over rewiring the service to the transient reader, which leaves a storing class one wiring change from returning. Governs R9.
- KTD11. **The web page's re-run copy moves from the session to a memory-backed cache inside the web pod.** (session-settled: user-approved -- chosen over holding nothing and asking for a second upload, over leaving the session copy as separate work, and over keeping the copies in Redis beside the limiter's state: the page keeps working, nothing reaches Postgres or a backup, and a flood of copies cannot push out a rate counter or a slot lease.) The session keeps a random key, the file name and the content type. The file bytes and the processed arrays live in a second Django cache, file-based on a size-capped in-memory volume that the three workers share, for an hour by default and only for a file of 2 MB or less. Outside the clusters that cache falls back to a temporary directory. When the copy is gone, as after a pod restart, the page asks for the file again. Governs R9.
- KTD12. **The API builds its classification response through one projection.** The projection drops `reliable`, `reliable_matches` and the DASH `embedding`, and adds the calibration status of KTD2, which reads uncalibrated for every current model. The embedding is an internal 1,024-value activation that only the web twins flow uses, and it sits ahead of the answer in the body. The classifiers and the web UI, which read all three, are unchanged. The rest of the success body keeps its current shape and is marked provisional until step 3. Governs R29, R12.
- KTD13. **Every error on the converted routes goes through one renderer.** The converted routes are classify, redshift, batch and model management. A table maps each exception class to a code and status. An unexpected failure answers with a fixed message, and the exception text goes only to the log. A wrong method and an unknown API path answer in the same shape. A redshift that cannot be estimated is a refusal, not a 200 with nulls. An unknown key in `params` is refused by name, each known key's value is checked for type and length, and the usage event records only the validated values, which keeps arbitrary content out of the recorded parameters (R9). An unknown model and a gated model share one code. Emitters that GET routes also use add the new members beside the existing `detail`, so R16 holds. Governs R14.
- KTD14. **The OpenAPI document stays hand-written and is served by a view at `/astrodash/api/v1/openapi.json`.** The file moves to `app/astrodash/api/openapi.json` so it ships in the image and runs in CI. The view fills in the version, the deployment's own origin as the only server, and the limit values from settings. Tests validate the document, compare its paths with the URL configuration in both directions, and validate the reopened routes' refusals against its error schema. A generator was not chosen because the views are plain Django functions and neither sibling generates. Governs R27, R5.
- KTD15. **A management command reports the uploads stored before this change, and deletes nothing.** (session-settled: user-directed -- chosen over a command that also deletes when told to, and over no command: the maintainer decides what to do with older uploads after seeing what is there.) It counts three places: files under `spectra/` that the image's data manifest does not name, `astrodash_spectra` rows with no source spectrum id, and session rows that hold either of the two upload keys. It gives each count with a size and a date range, counts session rows it could not decode, and prints no file name or content. The 779 files the manifest ships under `spectra/` are shipped data and are counted separately.
- KTD16. **Batch inputs, status and results may live only in the in-memory Redis, with an expiry on every key.** PR3 turns Redis persistence off, bounds its memory and sets it never to evict, so limiter state cannot be dropped and a full store refuses (KTD7). The rest of batch is decided in the step 4 pass.
- KTD17. **Values computed from a web upload stay in the session.** (session-settled: user-directed -- chosen over moving the DASH embedding into the re-run copy's cache entry: only the uploaded file and its processed arrays count as the upload.) The embedding and the formatted results stay where they are, and the privacy page says so (U11). Governs R9.

| Topic | Position in the spec draft | Why |
|---|---|---|
| Error body | Flat members `code`, `message`, `retryable`, with optional `param` and `retry_after_seconds`. The HTTP status marks it as an error. | Crossmatch's published REST contract already has this shape, so nothing stable breaks. SELDON's read API is labeled unstable. |
| Over limit | 429 `rate_limited` when this caller is over its limit, 503 `busy` when the service is at capacity, 503 `service_unavailable` when a dependency is down. All carry `Retry-After` and `retry_after_seconds`. | Both siblings already separate a non-retryable "too expensive" (400) from a retryable "unavailable" (503 with `Retry-After`). Neither REST API has a per-caller limit, so the 429 and the body retry time are new. The two codes are the ones Crossmatch's chat limiter already uses. |
| Several items in one answer | One entry per input, in input order, each with a `status` code. A refused entry carries an `error` object with the same members. The HTTP status is 200. | Both siblings already do this. |
| Caveats | A `caveats` list of `{code, message}` with optional `detail`, in the body. | SELDON's form. Crossmatch's prose caveats map onto codes. |
| Provenance | A `provenance` object with `service_version` and `contract_version`. Each service adds its own members. | Crossmatch's form. AstroDash adds model identity, model version and input source (R2). |
| Calibration | A probability is accompanied by a calibration status of `calibrated` or `uncalibrated`. | R2 and R12. SELDON declares the same fact per model as `uncertainty_calibrated`. |
| Identifiers | Decimal strings are always accepted and always emitted. | Common to both. |
| Scope | Each service publishes what it does not answer in its service description. | The roadmap's `does_not_answer`, which exists today only in Crossmatch's MCP layer. |
| Older shapes | A response whose top level cannot take new members is outside the contract until a conformant route exists. | Lets AstroDash's bare-array model list stay additive under R16. |

### High-Level Technical Design

A request to a reopened route passes the guard of KTD5 before any body is read.

```mermaid
flowchart TB
  A[POST classify or redshift] --> B{Switch on?}
  B -->|no| R1[Refuse: not_available]
  B -->|yes| C{Declared length within cap?}
  C -->|no| R2[Refuse: payload_too_large or length_required]
  C -->|yes| D{Limiter store reachable?}
  D -->|no| R3[Refuse: service_unavailable, retry time]
  D -->|yes| E{Caller within rate limit?}
  E -->|no| R4[Refuse: rate_limited, retry time]
  E -->|yes| F{API slot and site-wide slot free?}
  F -->|no| R5[Refuse: busy, retry time]
  F -->|yes| G[Spend one request of the allowance, parse the body under the byte cap]
  G --> H[Classify, project the result, release both slots]
```

The three changes reach the clusters in this order.

```mermaid
flowchart TB
  P1[PR1 merged, spec tagged] --> P2[PR2 merged to main]
  P3[PR3 merged: Redis in memory only] --> D1
  P2 --> D1[DEV image and DEV switch on]
  D1 --> D2[Verify on DEV, time each model, report stored uploads]
  D2 --> D3[Set PROD limit values]
  D3 --> D4[Release tag, PROD image and PROD switch on]
  D4 --> D5[Verify on PROD, report stored uploads]
```

### System-Wide Impact

- **Privacy commitments.** The privacy page, the address function's documentation and the operator doc all change wording in the same pull request as the limiter (U11). A test pins the page's sentence today and changes with it.
- **Every cache user.** The new cache timeouts apply to the twins gate and the WISeREP throttle as well. Both already tolerate a cache error, so a stalled Redis now degrades them in a second instead of hanging a worker.
- **Twins uploads.** An API classification can hold one of the site-wide slots, so a twins upload may be told the site is busy slightly more often. No twins code path changes.
- **Backups.** Nothing in this plan deletes stored data, so the backup's restore test, which counts rows and files, is unaffected. New uploads stop adding files under `spectra/`.
- **Web pod restarts.** Merging PR3 recreates the web pod once on DEV and once on PROD, and so does every later change to a config value. Each is the same brief outage as a deploy.
- **Usage metrics.** Events are unchanged. Classifications by the API surface start to appear once the switch is on.
- **The unmerged gated-model branch.** It edits the same reader, service and view files. PR2 lands on `main` first, and that branch rebases across it.

### Risks

| Risk | Effect | Handling |
|---|---|---|
| PROD's web pod has one CPU | A web classification slows while an API one runs, so F3 holds only in part | Cap of one API classification (KTD8); time it on DEV before PROD; raising the CPU limit is listed follow-up work |
| A lease held by a killed worker | The API refuses for up to the lease time after a deploy that interrupts a classification | Accepted; the refusal carries a retry time; verify once on DEV |
| The address the app sees is not the caller's | Every caller shares one allowance, or the limit does nothing | Rollout step: two callers on different networks get separate allowances on DEV |
| Callers behind one shared address | One allowance for a whole institution | Accepted until per-client identity exists; the limit is a setting |
| Redis or the web pod restarts | Counters and slots vanish with Redis; re-run copies vanish with the pod | Accepted: the limit resets and a visitor uploads again |
| A by-name fetch holds the API slot while it waits on WISeREP | Other API callers are refused as busy for up to a few minutes while no CPU is in use | Accepted: the fetch occupies a worker, which is what the cap protects; revisit if by-name traffic dominates |
| A refusal sent before the body is read | The ingress may show a gateway error for a large upload instead of the refusal | Rollout step 4 sends an over-cap upload through the ingress; if the refusal does not arrive, the guard reads and discards the body up to a bound first |
| The placeholder limits are wrong | Refusals too early, or workers held too long | Values are settings per environment, set from the DEV timing |
| The tagged spec differs from KTD2 | Codes or member names in PR2 change | PR2 starts after the tag; codes live in one module |

### Rollout

1. PR1 is merged and the spec is tagged.
2. PR2 is merged to `main`. PR3 is merged at any time before step 3 of this list.
3. DEV gets an image with PR2 (see the gate in Outstanding Questions) and its switch is turned on in the gitops values. Any change to a switch or a limit recreates the web pod.
4. On DEV: the footer shows the new version; the served OpenAPI document names DEV as its only server and shows DEV's limits; classify works by name and by file; redshift works; a burst is refused with a retry time; an upload over the byte cap, sent through the ingress, is refused in the shared shape; two callers on different networks have separate allowances; no file, row or session payload appears for an upload. Each model's classification is timed. The stored-upload report is run and its output kept for the maintainer.
5. PROD's limit values are set from the timing. A release tag is cut, PROD gets the image and its switch, the same checks run, and the stored-upload report is run.

---

## Implementation Units

| Unit | Title | Main files | Depends on |
|---|---|---|---|
| U1 | Shared agent response contract spec | `SPEC.md` in `scimma/agent-response-contract` | - |
| U2 | Contract module and one error shape | `app/astrodash/api/contract.py`, `app/astrodash/views.py` | U1 |
| U3 | Classification switch and closed-route refusals | `app/astrodash/config/settings.py`, `app/astrodash/views.py` | U2 |
| U4 | Readers stop storing uploads | `app/astrodash/infrastructure/storage/file_spectrum_repository.py` | - |
| U5 | Web re-run copy moves to the cache | `app/astrodash/ui_views.py` | - |
| U6 | Request guard with byte caps | `app/astrodash/api/guard.py` | U2, U3 |
| U7 | Per-caller rate limit | `app/astrodash/api/guard.py`, `app/astrodash_project/settings.py` | U6 |
| U8 | Concurrency cap | `app/astrodash/api/guard.py` | U6 |
| U9 | Response projection | `app/astrodash/api/projection.py` | U2 |
| U10 | Served OpenAPI document | `app/astrodash/api/openapi.json`, `app/astrodash/api/openapi.py` | U3, U7, U8, U9 |
| U11 | Privacy notice and docs | `app/astrodash/templates/astrodash/privacy.html`, `docs/api/` | U7 |
| U12 | Stored-upload report | `app/astrodash/management/commands/report_stored_uploads.py` | U4, U5 |
| U13 | Chart: Redis in memory only, web pod copy volume, new settings | `../astrodash-k8s-gitops/apps/astrodash/` | - |

### PR1: Shared agent response contract

Waits on: nothing in code. The repository must exist first (see Outstanding Questions).

**Target repo:** `scimma/agent-response-contract`. Paths in U1 are relative to it.

### U1. Shared agent response contract spec

- **Goal:** A tagged, citable spec that says how a SCiMMA tool answers, refuses and describes where an answer came from.
- **Requirements:** R1, R2.
- **Dependencies:** none.
- **Files:** `SPEC.md`, `README.md`, `CHANGELOG.md`.
- **Approach:**
  1. Write the spec from what Crossmatch and SELDON do today, citing the file in each repository that shows it.
  2. Take the positions of KTD2 where they differ, and give each a normative statement and one JSON example.
  3. Add the spectrum-specific members AstroDash needs: calibration status, model identity and version, input source.
  4. End with a table of where each service already conforms and where it does not, so each service's own plan can pick up its gaps.
  5. Version it `1.0` and state how a change is versioned.
- **Patterns to follow:** `packages/seldon-model-contract/SPEC.md` in `scimma/seldon-service` for form; `crossmatch/api/contract.py` in `scimma/crossmatch-service` for the error members and code style.
- **Test scenarios:** Test expectation: none -- a prose spec with no code.
- **Verification:** Every row of the KTD2 table has a normative statement and an example that parses as JSON. The maintainer has approved the pull request and tagged the spec.

### PR2: Reopen and harden

Waits on: PR1, needed before this group can start, because U2 takes its codes and member names from the tagged spec. PR2 is a separate pull request because it is in a different repository.

### U2. Contract module and one error shape

- **Goal:** Every refusal and error on the converted routes has the shared shape, with a code a program can act on.
- **Requirements:** R14, R4, AE2; KTD3, KTD13.
- **Dependencies:** U1.
- **Files:** create `app/astrodash/api/__init__.py`, `app/astrodash/api/contract.py`, `app/astrodash/tests/test_api_contract.py`; modify `app/astrodash/views.py`, `app/astrodash/api_urls.py`, `app/astrodash/middleware.py`; update `app/astrodash/tests/test_api_model_type.py`, `app/astrodash/tests/test_api_object_parameter.py`, `app/astrodash/tests/test_configuration_errors.py`.
- **Approach:**
  1. Define the codes, the error type and the renderer in `contract.py`, with the pinned contract tag.
  2. Add the table from exception class to code and status, and use it in the converted views in place of the `detail` helper.
  3. Refuse unknown `params` keys by name, check each known key's value for type and length, build the usage event's recorded parameters from the validated values, and turn a failed redshift estimate into a refusal.
  4. Answer a wrong method and an unknown path under the API prefix in the same shape.
  5. Have the configuration-error middleware add the new members beside `detail`.
- **Patterns to follow:** `ApiError` and `error_response` in Crossmatch's `crossmatch/api/`; the existing ambiguous-designation payload, whose `objects` list stays as the caller's choices.
- **Test scenarios:**
  - A classify call with a missing model type returns the shared shape with a code, a message and `retryable` false.
  - Covers AE2. A post to model upload returns `sign_in_required` in the same members as every other refusal.
  - A gated model and an unknown model return identical bodies and statuses.
  - A `params` object with a misspelled key is refused, and the body names the key.
  - A known key carrying a value of the wrong type, or an object name over the length bound, is refused by name, and no usage event is recorded.
  - A redshift request whose estimate fails returns a refusal, not a 200 with nulls.
  - An exception raised inside classification returns the fixed message, and the exception text is absent from the body.
  - A GET to classify and a request to an unknown API path both return the shared shape.
  - An ambiguous object name returns the code and the list of matching objects.
  - A GET reference route that fails still returns its existing `detail` member.
- **Verification:** No converted route can return a body without `code` and `message` on a 4xx or 5xx.

### U3. Classification switch and closed-route refusals

- **Goal:** Classify and redshift open with one per-environment switch, and nothing else opens with them.
- **Requirements:** R3, R4; KTD4.
- **Dependencies:** U2.
- **Files:** modify `app/astrodash/config/settings.py`, `app/astrodash/views.py`; create `app/astrodash/tests/test_api_switch.py`; update the tests that patch `API_WRITES_ENABLED`.
- **Approach:** Add the settings field, replace the import-time flag and its decorator, and give the three closed families their fixed refusals. Remove every reference to the old variable from `app/`, `env/`, `docker/` and `docs/api/`.
- **Patterns to follow:** `core/gate_config.py` for treating the committed `SECRET_KEY` as unconfigured; `test_settings_env_binding.py` for how a new field is exercised.
- **Test scenarios:**
  - With the switch off, classify and redshift refuse with `not_available` and no service is called.
  - With the switch on and a real `SECRET_KEY`, classify reaches the classification service.
  - With the switch on and the committed fallback key, classify still refuses.
  - Model upload, update and delete refuse with `sign_in_required` whether the switch is on or off.
  - Batch refuses with `not_available` whether the switch is on or off.
  - Setting the old variable to true opens nothing.
- **Verification:** The old variable appears nowhere under `app/`, `env/`, `docker/` or `docs/api/`. `CHANGELOG.md` and the planning documents keep their historical mentions.

### U4. Readers stop storing uploads

- **Goal:** No upload leaves a file or a database row on any path.
- **Requirements:** R9; KTD10.
- **Dependencies:** none.
- **Files:** modify `app/astrodash/infrastructure/storage/file_spectrum_repository.py`, `app/astrodash/infrastructure/storage/wiserep_spectrum_repository.py`, `app/astrodash/views.py`; create `app/astrodash/tests/test_upload_retention_posture.py`; update `app/astrodash/tests/test_spectrum_retention.py`, `app/astrodash/tests/test_wiserep_repository.py` and the API test mocks that stub `save_spectrum`.
- **Approach:** Remove the save from each reader and the directory creation from the repository, delete the transient subclass, and remove the save call from `/process`. The by-name path keeps its own retention, which does not go through these readers.
- **Execution note:** Write the posture test first and watch it fail on each path.
- **Test scenarios:**
  - A file classified through the API leaves no file under the storage directory and no spectrum row.
  - A file classified through the web page leaves no file under the storage directory.
  - A file read by the batch service leaves no file under the storage directory.
  - Each of the five readers still returns the same parsed spectrum for its sample file.
  - A spectrum classified by name is still found in the by-name cache on a second call.
- **Verification:** The posture test passes for the API, web and batch paths, and the repository holds no code that writes under `spectra/`.

### U5. Web re-run copy moves to the cache

- **Goal:** The web page still re-runs without a second upload, and the session row no longer holds the spectrum.
- **Requirements:** R9; KTD11, KTD17.
- **Dependencies:** none.
- **Files:** modify `app/astrodash/ui_views.py`, `app/astrodash/config/settings.py`, `app/astrodash_project/settings.py`; create `app/astrodash/tests/test_classify_upload_copy.py`; update `app/astrodash/tests/test_model_access.py`.
- **Approach:** Add the second cache of KTD11 to the Django settings, with its location taken from the environment. Store the file bytes and the processed arrays there under a random key with the configured expiry, keep only the key and the file's name and type in the session, and delete the cache entries wherever the session keys are removed today. A file over the size limit, a cache error or a missing entry leaves the page asking for the file. The new settings must not begin with `web_`, which `test_settings_env_binding.py` reserves.
- **Patterns to follow:** the existing rebuild of the uploaded file from the session in `ui_views.classify`; `LOCMEM_CACHE` overrides in `test_twins_upload.py`.
- **Test scenarios:**
  - After an upload, the session holds no file content and no processed arrays.
  - A second post with changed settings and no file re-runs from the cached copy.
  - After the copy expires, the same post asks for the file and does not fail.
  - A file over the size limit classifies once and is not cached.
  - A cache that raises on write still returns the classification.
  - Leaving the classify flow removes the cache entries along with the session keys.
  - The copy is written to the second cache and never to the default one.
- **Verification:** A session row written by the classify page contains neither the file nor the arrays.

### U6. Request guard with byte caps

- **Goal:** An oversized or unsized request is refused before its body is read.
- **Requirements:** R25; KTD5, KTD9.
- **Dependencies:** U2, U3.
- **Files:** create `app/astrodash/api/guard.py`, `app/astrodash/tests/test_api_guard.py`; modify `app/astrodash/config/settings.py`, `app/astrodash/views.py`, `app/astrodash/infrastructure/storage/file_spectrum_repository.py`, `app/astrodash/upload_preflight.py`.
- **Approach:** Build the guard as one decorator for classify and redshift that owns the order of KTD5. This unit supplies the switch check, the declared-length check and the capped upload handler; U7 and U8 add their checks to it. The FITS reader opens the file without memory mapping and runs the decoded-size check, with the limit passed in, before it reads any data. The reader is shared, so the web page gains the same check.
- **Patterns to follow:** `declared_length_refusal`, `CappedMemoryUploadHandler` and the `_bounded_upload` wrapper for twins; `check_fits_decoded_size` in `app/astrodash/upload_preflight.py`.
- **Test scenarios:**
  - A classify request declaring more than the cap is refused with `payload_too_large` naming the limit, and the upload handler never runs.
  - The capped upload handler, fed more bytes than the cap directly, stops the upload and records the refusal. This is a handler-level test, because the request stream never delivers more than the declared length.
  - A tile-compressed FITS file under the byte cap is refused, and its data is never decoded.
  - A request with no declared length is refused with `length_required`.
  - A file exactly at the cap is accepted.
  - The same three refusals apply to redshift.
- **Verification:** No reopened route reads a body larger than the configured cap.

### U7. Per-caller rate limit

- **Goal:** One caller cannot spend more than its allowance, and no address is stored or logged in the clear.
- **Requirements:** R5, R28, F3, AE1; KTD6, KTD7.
- **Dependencies:** U6.
- **Files:** modify `app/astrodash/api/guard.py`, `app/astrodash/config/settings.py`, `app/astrodash_project/settings.py`; create `app/astrodash/tests/test_api_rate_limit.py`.
- **Approach:** Read the address only through `client_address()`, hash it as KTD6 says, and count in the cache. Add the cache timeouts of KTD7. The limiter's source must not spell a forwarding header's name, even in a comment, because the address guard scans lines.
- **Patterns to follow:** the counter on the cache's atomic operations and the frozen-clock tests in Crossmatch's `crossmatch/chat_mcp/limits.py`; `test_the_cache_key_holds_no_raw_cookie_value` in `test_twins_upload.py`.
- **Test scenarios:**
  - Covers AE1. A caller at its limit is refused with `rate_limited`, a retry time in the body and in `Retry-After`, and no classification runs.
  - After the retry time passes on a frozen clock, the next request is accepted, and the previous minute's counter is gone from the cache.
  - Two callers with different addresses have separate allowances.
  - Two IPv6 addresses in one /64 share an allowance.
  - Classify and redshift draw on the same allowance.
  - A request refused as rate limited, as busy or as too large leaves the caller's counter unchanged.
  - No cache key and no log line contains the caller's address.
  - A cache that raises refuses with `service_unavailable` and a retry time, and no classification runs.
- **Verification:** `test_usage_address_posture.py` passes unchanged.

### U8. Concurrency cap

- **Goal:** API classification never takes the worker the web UI and the probes need.
- **Requirements:** R6, R8, R24, F3; KTD8.
- **Dependencies:** U6.
- **Files:** modify `app/astrodash/api/guard.py`, `app/astrodash/twins_upload_limits.py`, `app/astrodash/config/settings.py`; create `app/astrodash/tests/test_api_concurrency.py`, `app/astrodash/tests/test_api_reopened_routes.py`.
- **Approach:** Export the site-wide slot key from the twins module so one place names it, then take both leases in the guard and release them when the view ends, including on an exception. The twins gate's own behavior does not change.
- **Patterns to follow:** `UploadGate` in `app/astrodash/twins_upload_limits.py`.
- **Test scenarios:**
  - With the API cap at 1 and one classification in progress, a second is refused with `busy` and a retry time.
  - With both site-wide slots held by twins uploads, an API classification is refused.
  - A view that raises still releases both leases.
  - A lease that is never released expires, and the next request is accepted.
  - Integration, through the test client with the in-memory cache: classify by file, classify by name and redshift each succeed, each refuse correctly on a bad input, and each refuse when over the rate limit.
- **Verification:** With the caps at their PROD values, heavy work can hold at most two of three workers.

### U9. Response projection

- **Goal:** No API classification carries a trust flag derived from an uncalibrated probability, and each one says its probability is uncalibrated.
- **Requirements:** R29, R12, AE5; KTD12.
- **Dependencies:** U2.
- **Files:** create `app/astrodash/api/projection.py`, `app/astrodash/tests/test_api_projection.py`; modify `app/astrodash/views.py`.
- **Approach:** Pass each classifier result through the projection in the classify view. Leave the classifiers, the batch service and `ui_views.py` alone.
- **Test scenarios:**
  - A DASH result returned by the API has no `reliable` key in any match, no `reliable_matches` and no `embedding`.
  - A 1D CNN result and a user-model result have no `reliable` key at any depth.
  - Covers AE5. Every classification the API returns carries the calibration status, and it reads uncalibrated.
  - The class, probability, redshift and class probabilities are unchanged by the projection.
  - The web classify page still shows its reliability marker for the same result.
- **Verification:** A search of an API classify response for `reliable` and `embedding` finds nothing.

### U10. Served OpenAPI document

- **Goal:** An agent can fetch, from the deployment it is about to call, a document that is true for that deployment.
- **Requirements:** R27, R5; KTD14.
- **Dependencies:** U3, U7, U8, U9.
- **Files:** move `docs/api/openapi.json` to `app/astrodash/api/openapi.json`; create `app/astrodash/api/openapi.py`, `app/astrodash/tests/test_openapi_document.py`; modify `app/astrodash/api_urls.py`, `app/requirements.txt`, `docs/api/openapi.md`, `app/astrodash/tests/test_api_object_parameter.py`.
- **Approach:**
  1. Move the file and bring it up to date for the converted routes: the error schema and codes, the limits, the closed routes' refusals, and a note that the reopened routes' success bodies are provisional until step 3.
  2. Serve it from a view that fills in the fields of KTD14 on each request. The version must come from `settings.APP_VERSION`, which `test_no_version_literals.py` enforces for Python.
  3. Add `openapi-spec-validator` for the tests.
  4. Move the three documentation checks out of `test_api_object_parameter.py`, where they skip in the container.
- **Patterns to follow:** the `openapi_validate` fixture and `test_openapi_completeness.py` in Crossmatch; `ui_views.team_members` for serving a JSON file from the package.
- **Test scenarios:**
  - The served document validates as OpenAPI 3.1.
  - Every route in `api_urls.py` has a path in the document, and every path in the document has a route.
  - The document's only server is the origin the request came to.
  - The rate limit and byte cap in the document equal the settings, and change when a setting is patched.
  - No credential-gated model's id appears anywhere in the document.
  - Each refusal produced by the tests of U2, U6, U7 and U8 validates against the document's error schema.
  - The document is served without sign-in and while the classification switch is off.
- **Verification:** The document tests run, not skip, in the CI container.

### U11. Privacy notice and docs

- **Goal:** What AstroDash publishes about addresses, uploads and limits matches what the code does.
- **Requirements:** R28, R9, R5; KTD6, KTD11, KTD17.
- **Dependencies:** U7.
- **Files:** modify `app/astrodash/templates/astrodash/privacy.html`, `app/astrodash/core/usage/client_address.py`, `docs/admin/usage-metrics.md`, `docs/api/security.md`, `docs/api/errors.md`, `docs/api/endpoints/process-spectrum.md`, `docs/api/endpoints/estimate-redshift.md`, `docs/api/endpoints/batch-process.md`, `docs/api/endpoints/models.md`; update `app/astrodash/tests/test_usage_banner_and_privacy.py`.
- **Approach:** State the limiter's use of a keyed, short-lived hash of the address on the privacy page and in the operator doc, and widen the address function's documented use. Replace the documented 600-a-minute limit and the old error body with what now runs. The batch and model pages gain only a note that the routes are closed and what they answer. The project's `CLAUDE.md` is not tracked, so recording the new package, the switch and the working test command there is a local edit outside the pull request.
- **Test scenarios:**
  - The privacy page says the address is used, in hashed form, to limit API requests and is not stored otherwise.
  - The page still says the contents of an uploaded file are never recorded.
  - The page says that values computed from an upload, such as the results shown, are kept with the session for its two weeks.
- **Verification:** No page under `docs/api/` describes a limit or an error body that the code does not have for the reopened routes.

### U12. Stored-upload report

- **Goal:** The maintainer can see what was stored before this change, in each environment, without anything being deleted.
- **Requirements:** R9; KTD15.
- **Dependencies:** U4, U5.
- **Files:** create `app/astrodash/management/commands/report_stored_uploads.py`, `app/astrodash/tests/test_report_stored_uploads.py`, `docs/admin/stored-uploads.md`.
- **Approach:** Count the three places of KTD15 and print totals, sizes and date ranges only. Tell shipped files from stored uploads by the data manifest in the image. Open the database read-only and write nothing. The admin page says where uploads were stored before the change, how to run the report, and that backup copies, restores from older dumps and a shelved cluster's volumes hold the same data.
- **Patterns to follow:** the existing commands in `app/astrodash/management/commands/`.
- **Test scenarios:**
  - A run against a seeded volume and database prints a count, a size and a date range for files, rows and sessions.
  - A file the manifest names is counted as shipped, and a file it does not name is counted as a stored upload.
  - A by-name row with a source id is not counted.
  - A session row that cannot be decoded is counted as undecodable.
  - A missing storage directory is reported, not raised.
  - No file, row or session is changed by a run, and the output contains no file name.
- **Verification:** Run on a database and volume seeded with uploads, the report's counts match the seed, and a second run prints the same counts.

### PR3: Chart change

Waits on: nothing. It can merge before or after PR2, because an image that does not know the new settings ignores them. PR3 is a separate merge request because it is in the gitops repository.

**Target repo:** `astrodash-k8s-gitops`. Paths in U13 are relative to `apps/astrodash/`.

### U13. Chart: Redis in memory only, new settings

- **Goal:** Nothing held in Redis reaches a disk, a full Redis refuses writes instead of dropping limiter state or dying, the web pod has an in-memory place for re-run copies, and each environment can set its switch and limits.
- **Requirements:** R9, R3; KTD4, KTD11, KTD16.
- **Dependencies:** none.
- **Files:** modify `templates/deployment-redis.yaml`, `templates/deployment-app.yaml`, `values.yaml`, `values-dev.yaml`, `values-prod.yaml`, `README.md`.
- **Approach:** Start Redis with persistence off, a memory ceiling below its container limit, and no eviction. Give the web container a size-capped, memory-backed volume and point the second cache of KTD11 at it. Add a checksum of the rendered config to the web pod template, so a config change recreates the pod. Add the switch to the shared config as off, and the limit settings per environment. Turning a switch on is a later values change in Rollout, not part of this unit.
- **Patterns to follow:** `ASTRODASH_TWINS_UPLOAD_MAX_CONCURRENT` under `config:` in the environment values files.
- **Test scenarios:** Test expectation: none -- chart configuration with no application behavior.
- **Verification:** The rendered chart for DEV and for PROD differs from `main` only in the Redis arguments, the web pod's new volume, the config checksum and the new config keys, and the merge request description carries that render diff.

---

## Verification Contract

| Check | How | Applies to |
|---|---|---|
| Test suite | `docker compose --file docker/docker-compose.yml --file docker/docker-compose.dev.yaml --env-file env/.env.default --env-file env/.env.dev --profile slim_dev exec -T app bash -c 'python manage.py test astrodash.tests users.tests'` with the stack up through `run/astrodashctl slim_dev up` | PR2 |
| Source guards | `test_dispatch_posture`, `test_usage_address_posture`, `test_no_version_literals`, `test_settings_env_binding` and `test_migrations_current` pass without edits to the guards | PR2 |
| Formatting | `black` on every changed Python file | PR2 |
| Document checks run | The tests in `test_openapi_document.py` report as run, not skipped, in the container | PR2 |
| CI | The `scimma/astrodash` workflow passes on the pull request; "no checks reported" counts as failing | PR2 |
| Chart render | `helm template` for DEV and PROD, compared with `main` | PR3 |
| Rollout checks | Step 4 of Rollout on DEV, repeated on PROD | after deploy |

`run/astrodash.test.sh` does not work and is not used. One failure predates this work: `test_model_access.EntryLinkTokenTests.test_committed_signing_key_refuses_to_mint`, which comes from the local environment file.

---

## Definition of Done

- PR1: the spec is merged and tagged, and every KTD2 row has a normative statement and an example.
- PR2: every unit's verification holds, the suite and CI pass, and the pull request is open on `scimma/astrodash` with the plan and its grounding dossier committed as their own `docs:` commit.
- PR3: the merge request is open with its render diff, and the switch is off in both environments.
- The switch stays off on PROD until the DEV timing has set PROD's limit values.
- No abandoned approach remains in any diff, and no test was skipped or weakened to pass.
