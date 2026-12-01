---
title: Usage Metrics for Funding Reports - Plan
type: feat
date: 2026-11-20
topic: usage-metrics-influxdb
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# Usage Metrics for Funding Reports - Plan

## Goal Capsule

- **Objective:** For any reporting period after launch that is still within retention (R22), SCiMMA can fill every blank in the usage paragraph of its annual funding report (R24) from recorded PROD data, and every visitor has been told what is recorded and has chosen whether to be identified.
- **Means:** The app sends usage events over HTTPS to the InfluxDB instance the SCiMMA team has provided, and a report command reads them back (KTD1, KTD2, KTD9).
- **Product authority:** The maintainer decides scope. InfluxDB as the store is a SCiMMA team decision and is not reopened here.
- **Open blockers:** None for starting. U2 proceeds on the assumption that the provided credentials reach a 1.x-style write and query interface; the maintainer's credential check in Operational Notes confirms it.
- **Execution profile:** Two PRs on `scimma/astrodash` and one merge request on the gitops repo. PR1 records events without identity. PR2 adds consent, identity, the privacy notice and the report. The merge request adds chart support with recording off. U11 needs the maintainer's upload before its manifest commit, and enabling recording needs the maintainer's sealed secrets.
- **Stop conditions:** Stop and ask if the credential check shows no 1.x-style interface; if a guard test would have to be weakened; if the gitops checkout has uncommitted work when a branch switch is needed; if DEV shows the app cannot see the visitor's address; and before any change under `argocd-apps/`.
- **Who finishes:** The agent implements, tests, pushes feature branches to the `bot` remotes and opens the two PRs and the merge request. The maintainer merges, tags and deploys, uploads the lookup data, seals the secrets, enables recording per environment, approves the privacy notice text, and runs the credential check and the report.

---

## Product Contract

### Summary

AstroDash records one usage event in SCiMMA's InfluxDB for each successful classification and each use of the twins explorer, carrying everything the visitor submitted.
Every visitor sees a consent banner and can read a short privacy notice page.
Events from a visitor who accepts also carry a pseudonymous visitor ID, a country and a network owner; all other events carry no identity.
A report command turns the events into the figures the annual report needs.
The app sends events itself after each response is delivered, so recording never holds up a visitor.

### Problem Frame

SCiMMA reports to its funding agency each year and has to show that researchers use AstroDash.
The SCiMMA team has set up InfluxDB for service metrics and left each service to decide what to record.

AstroDash keeps nothing today that would support a usage figure.
A classification through the web UI stores its result in the visitor's session and nowhere else; only the REST `process` route writes a database row, and that row describes the spectrum, not the visit.
Twins exploration is not recorded at all.
No view requires login, so no visitor is identified in any way.
The REST classification routes, `process` and `batch-process`, are switched off in DEV and PROD today: they return 403 unless `ASTRODASH_API_WRITES_ENABLED` is set, and neither environment sets it.
The in-memory request counter in `app/astrodash/core/monitoring.py` has no callers.

`STRATEGY.md` already names weekly active astronomers and returning astronomers as key metrics, and nothing measures them.
The site has no privacy policy, terms of use, or cookie notice, so identifying visitors would be its first collection of personal data.

### Key Decisions

- **Every event carries everything submitted through the form or the REST API.** Governs R3, R4. (session-settled: user-directed -- chosen over a minimal event of time, model, source and visitor ID: the maintainer wants the full submission on record, and accepted that an object designation stored beside a network owner shows who examined which transient.)
- **The public twins explorer reports object selections from the browser.** Governs R5. (session-settled: user-directed -- chosen over recording page visits only, over counting FIND TWINS searches only, and over inferring selections from the page's byte-range requests for spectra: it is the only option that states the selected object outright, so unique supernovae can be counted.)
- **The browser is the identity, and the network address is used once and never stored.** Governs R12, R13, R14. (session-settled: user-directed -- chosen over storing raw IP addresses, over storing both, and over adding a prompt where researchers identify themselves: a browser ID is a steadier stand-in for a person across a twelve-month window, and no raw addresses are kept.)
- **Every visitor is treated as if in the EU: a consent banner and a privacy notice for all.** Governs R7, R8, R9, R17. (session-settled: user-directed -- chosen over setting the visitor ID cookie without a banner: the maintainer wants one rule for all visitors.)
- **A visitor who has not accepted still produces an event, with no identity.** Governs R15. (session-settled: user-directed -- chosen over recording nothing and over recording a bare count without submitted details: total classification and twins counts stay complete.)
- **Scripts and API callers are never identified.** They cannot see a banner, so their events fall under R15. (session-settled: user-approved -- chosen over an ID derived from a keyed hash of the caller's address: consistent with consent for everyone, at the cost that API callers are never counted as researchers.)
- **Recording is best effort.** Governs R19. (session-settled: user-approved -- chosen over durable delivery: a visitor's request is never slowed or failed, at the cost of events lost while InfluxDB is unreachable.)
- **Retention is a configured number of days, 90 by default.** Governs R22. (session-settled: user-directed 2026-11-30 -- replaces the earlier 25-month expiry after the credential check found SCiMMA's `astrodash` database keeps events 90 days. SCiMMA staff run the report monthly and compile yearly figures themselves from InfluxDB while events are kept; a yearly report straight from InfluxDB is no longer a goal.)
- **An event for a gated model carries the model's real ID.** Governs R3. (session-settled: user-directed -- chosen over a generic "gated model" label and over recording no event: the maintainer wants gated-model use counted and named like any other.)
- **A batch counts as one classification per spectrum.** Governs R2. The report counts classifications served, not form submissions.
- **The SCiMMA team's own use is counted like anyone else's.** Nothing distinguishes it, and no exclusion list is kept.
- **The reporting deliverable is a documented report command, not a dashboard.** Governs R24, R25, R26.

### Actors

- A1. Visitor: a researcher using the web UI in a browser.
- A2. API caller: a script or another tool calling the REST API.
- A3. Report author: the SCiMMA team member who produces the annual usage figures.
- A4. SCiMMA operators: the administrators and operators who can read InfluxDB and who act on erasure requests.

### Requirements

**What is recorded**

- R1. One usage event is recorded for each successful classification, whether it arrives through the UI classify page, the UI batch page, the REST `process` route or the REST `batch-process` route.
- R2. A batch produces one event per successfully classified spectrum, each marked as part of a batch.
- R3. A classification event carries the time, the environment, the surface (UI or API), the model that produced the result, whether the spectrum came by name or by upload, and every parameter the visitor submitted, including object name and filenames.
- R4. The contents of uploaded spectrum files are not recorded.
- R5. The public Spectral Twins explorer page reports each object selection to the server, and one event is recorded per selection, carrying the selected object's identity and the dataset. A selection is a visitor's action that brings a specific object's spectrum into view. Hovering, background prefetching, the object the page shows by default when it opens, and a redraw of the current object after a display-control change are not selections.
- R6. One event is recorded for each FIND TWINS search run on a classified spectrum, carrying the object designation when the spectrum came by name and marked as an uploaded spectrum when it did not.

**Consent**

- R7. Every visitor to the web UI sees a consent banner until they accept or decline, regardless of where they are.
- R8. The banner offers accept and decline with equal prominence, links to the privacy notice, and does not block use of the site.
- R9. Until a visitor accepts, no visitor-identifying cookie is set and no address lookup is made for their events. No answer counts as a decline.
- R10. A visitor can change their choice at any time from the privacy notice page. Withdrawing removes the visitor ID from the browser and stops identification on later events.
- R11. The choice is remembered in the browser, a decline included, without storing any identifier for a visitor who declined.

**Identity**

- R12. A visitor who accepts gets a random visitor ID in a first-party cookie that lasts long enough to recognize the same browser across a twelve-month reporting period. The server issues the ID in response to the accept action, sets the cookie itself, and can verify it; a request whose visitor ID does not verify is treated as having no accepted consent (R15), and its value is not recorded.
- R13. Events from a visitor who has accepted carry the visitor ID, plus a country and a network owner derived from the request's network address.
- R14. The network address itself is never written to InfluxDB, to application logs or to any other store, raw or hashed, and is never sent outside the cluster. Country and network owner are resolved from lookup data held locally.
- R15. An event from any request without an accepted consent carries no visitor ID, country or network owner, and is distinguishable as anonymous. This covers visitors who declined or have not answered, and API callers.
- R16. Events recorded before a visitor accepts are not linked to that visitor afterwards.

**Privacy notice**

- R17. A privacy notice page, linked from every page and from the banner, states what is recorded with and without consent, why, who can read it, how long it is kept, how to change the choice, and how to ask SCiMMA to erase past events.
- R18. Erasing a visitor's past events is a manual action by A4 on request; withdrawing consent does not erase them automatically.

**Delivery and environments**

- R19. Recording an event never delays or fails the request that caused it. When InfluxDB is unreachable the event is dropped.
- R20. DEV and PROD write to the same InfluxDB, and every event carries its environment.
- R21. Where no InfluxDB connection is configured, as in local development and CI, recording is off and the application behaves normally. Every environment logs at startup whether recording is on, and logs each dropped event.
- R22. Events are deleted after a configured number of days (`ASTRODASH_USAGE_RETENTION_DAYS`, default 90), which is the length of the InfluxDB retention policy they are written under. The app describes this period; InfluxDB enforces it. Startup warns when the two differ. The report command warns, and still reports from the events kept, when a period reaches back past it. Monthly raw extracts kept by reporting staff are held no longer than the retention period, and erasure requests cover them.

**Reporting**

- R23. Researcher, institution and country figures count consenting visitors only and are reported together with the share of events that carry an identity. The researcher figure is reported as "an estimated" count of consenting browsers, because one person who uses several browsers or clears cookies counts more than once. Institution and country figures are reported as "at least". An institution is a network owner that A3 judges, at report time, to be a research institution.
- R24. A documented report command produces, for PROD and a given reporting period, every figure in this paragraph:

  > In the reporting year AstroDash served ___ classifications to an estimated ___ distinct researchers at ___ institutions in ___ countries. Of those classifications, ___ % were from the DASH model, ___ % from the CNN model with no redshift, and so on. The researchers classified ___ supernovae by name from WISeREP and ___ uploaded spectra. ___ estimated distinct researchers at ___ institutions in ___ countries used the Spectral Twins explorer to explore ___ unique supernovae.

- R25. A visitor counts as having used the Spectral Twins explorer when they have at least one R5 selection or one R6 search. Unique supernovae explored are the distinct objects named in R5 selections and by-name R6 searches taken together, each counted once across all visitors in every consent state; a search on an uploaded spectrum adds none.
- R26. Supernovae classified by name are the distinct object designations across successful by-name classifications in the period, and uploaded spectra are the count of successful classifications of an uploaded spectrum. Both include every surface and every consent state.

The consent state decides what an event carries (R13, R15):

```mermaid
flowchart TB
  A[Successful classification or twins use] --> B{"Request carries an accepted consent?"}
  B -->|yes| C[Event with submitted details, visitor ID, country, network owner]
  B -->|"no: declined, unanswered, or API caller"| D[Event with submitted details and no identity]
  C --> E[InfluxDB, tagged DEV or PROD]
  D --> E
```

### Key Flows

- F1. A consenting visitor classifies a spectrum
  - **Trigger:** A1 opens the site for the first time.
  - **Actors:** A1
  - **Steps:** The banner appears. A1 accepts and receives a visitor ID. A1 classifies a spectrum. The result page renders as it does today.
  - **Outcome:** One event with the submitted details, the visitor ID, a country and a network owner.
  - **Covered by:** R1, R3, R7, R12, R13, R14
- F2. A visitor who declines or ignores the banner
  - **Trigger:** A1 uses the site without accepting.
  - **Actors:** A1
  - **Steps:** A1 declines, or leaves the banner unanswered, and classifies a spectrum or explores twins.
  - **Outcome:** Events with the submitted details and no identity. No visitor ID exists in the browser.
  - **Covered by:** R8, R9, R15, R11
- F3. An API caller classifies
  - **Trigger:** A2 posts to the REST `process` or `batch-process` route.
  - **Actors:** A2
  - **Steps:** The classification runs and the response is returned as today.
  - **Outcome:** One anonymous event per classified spectrum, marked as API.
  - **Covered by:** R1, R2, R15
- F4. Exploring twins
  - **Trigger:** A1 selects an object in the public explorer, or presses FIND TWINS on a classify result.
  - **Actors:** A1
  - **Steps:** The explorer page reports the selection, or the server runs the search.
  - **Outcome:** One twins event per selection or search, identified or anonymous by A1's consent state.
  - **Covered by:** R5, R6, R13, R15, R25
- F5. Withdrawing consent
  - **Trigger:** A1 opens the privacy notice page and withdraws.
  - **Actors:** A1, A4
  - **Steps:** The visitor ID is removed from the browser. Later events are anonymous. If A1 also asks for erasure, A4 deletes that visitor's past events by hand.
  - **Outcome:** No further identified events; past events remain unless erased on request.
  - **Covered by:** R18, R10, R17
- F6. Producing the annual figures
  - **Trigger:** A reporting period ends.
  - **Actors:** A3
  - **Steps:** A3 runs the report command for PROD and the period, and judges which network owners are research institutions.
  - **Outcome:** Every blank in the R24 paragraph is filled, with identity coverage stated.
  - **Covered by:** R20, R23, R24, R25

### Acceptance Examples

- AE1. **Covers R9, R15.** Given a first-time visitor who leaves the banner unanswered, when they classify a supernova by name, then one event exists with the model, the by-name source, the designation and the submitted parameters, with no visitor ID, country or network owner, and the browser holds no visitor ID.
- AE2. **Covers R12, R13, R14.** Given a visitor who has accepted, when they classify an uploaded spectrum, then the event carries their visitor ID, a country and a network owner, and no network address appears in it or in the application log for that request.
- AE3. **Covers R16.** Given a visitor who classifies once, then accepts, then classifies again, then the first event stays anonymous and only the second carries the visitor ID.
- AE4. **Covers R2.** Given a batch of ten spectra of which eight classify successfully, then eight events are recorded, each marked as part of a batch.
- AE5. **Covers R15.** Given a script that posts a spectrum to the REST `process` route, then the event is anonymous and marked as API.
- AE6. **Covers R5, R25.** Given a consenting visitor who selects one object three times and two other objects once each in the public explorer, then five selection events are recorded and the visitor contributes three unique supernovae.
- AE7. **Covers R6, R25.** Given a visitor who presses FIND TWINS on an uploaded spectrum, then one search event is recorded with no designation; the visitor counts as a twins user and adds no unique supernova.
- AE8. **Covers R10, R18.** Given a visitor who accepted last month and withdraws today, then the visitor ID is gone from the browser, their next event is anonymous, and last month's events still carry the ID.
- AE9. **Covers R19.** Given InfluxDB is unreachable, when a visitor classifies a spectrum, then the result is returned as usual and no event is recorded.
- AE10. **Covers R20.** Given the same classification made on DEV and on PROD, then two events exist that differ in environment, and the R24 figures for PROD count one.

### Success Criteria

- A3 can fill every blank in the R24 paragraph for a past period still within retention (R22) using only the documented report command, without reading application code.
- AE1 through AE4 and AE6 through AE9 are observed in InfluxDB from DEV before recording is enabled on PROD. AE5 is shown by an automated test, because the REST write routes stay switched off on DEV.
- After recording is enabled on PROD, an event tagged PROD from a real classification is observed in InfluxDB.
- A3 runs the report command for PROD each month, and compiles yearly figures from monthly extracts read straight from InfluxDB while events are kept (documented in the operator doc), so a recording gap or a low share of identified events is found while it is at most a month old.
- A reader of the privacy notice can tell what is recorded about them in each consent state without asking SCiMMA.

### Scope Boundaries

- Failed and refused attempts produce no event, so the completion rates in `STRATEGY.md` stay unmeasured.
- Asking researchers to identify themselves, by a prompt or by optional sign-in, is deferred. It is the obvious next step if the funder presses on the institutions figure.
- No dashboard is built.
- Use before launch is not backfilled; the first report covers a partial year.
- Events are not queued or retried while InfluxDB is unreachable (R19).
- API callers are not identified by key, address or any other means (R15).
- This work does not switch on the REST write routes. R1 and R2 cover them so that events are recorded if they are enabled later.
- The SCiMMA team's own use is not excluded from the counts.
- The other key metrics in `STRATEGY.md`, time from upload to result and citations, are not part of this work.
- Operational monitoring and alerting stay with the existing Prometheus stack in the gitops repo.
- The unused `app/astrodash/core/monitoring.py` and `app/astrodash/core/middleware.py` are neither reused nor removed here.
- Considered and not built: a rate limit on selection reports. The object is a field, so a flood cannot exhaust tag values; it can inflate the unique-supernovae figure, and junk names observed in a report would change this call. New visitor IDs are capped (KTD13).
- Considered and not built: an alert on client certificate expiry. The monthly report run notices dropped events; a missed month would change this call.
- Considered and not built: checking a reported object name against the bundle's metadata. The server checks its shape and the dataset ID only, because the metadata is about 73 MB per dataset.

### Dependencies / Assumptions

- This work must be complete on PROD before the separate identity work, which adds authentication and authorization, reaches PROD.
- The maintainer holds the InfluxDB credentials: a database name, a username and password, and a client certificate with its key. That is the InfluxDB 1.x style. Access from outside SCiMMA's network goes through a proxy that requires the certificate, and SCiMMA's standard client certificate lasts 365 days.
- One InfluxDB instance serves both environments. This is the maintainer's understanding and has not been confirmed with the SCiMMA team.
- Only SCiMMA administrators and operators can read InfluxDB, per the maintainer.
- The retention period (R22) depends on a retention policy on the database, which SCiMMA operators control. Verified 2026-11-30: the default policy `ninety_days` keeps 90 days; startup checks it on every start. SCiMMA's infrastructure code keeps monthly backups of the InfluxDB host for up to a year, so erased or expired events can persist that much longer.
- Erasure (R18) depends on the instance supporting deletion of one visitor's events and on A4 holding a credential allowed to delete. Not verified.
- The credential each cluster holds should be able to write AstroDash usage events and nothing else, and DEV and PROD should hold separate credentials. Whether the instance supports this is a question for the SCiMMA operators.
- The application can see the visitor's real network address in the clusters. Traefik listens on host ports and proxies straight to the app server, which normally passes the address in a forwarding header. No code reads that header today, and this has not been checked against a live request. If it is wrong, R13 cannot be met without an ingress change.
- The clusters run two gunicorn workers; local Docker Compose runs one. In local Docker Compose, nginx sets no forwarding header, so the app would see nginx's address. Country and network-owner lookup can first be exercised on DEV.
- Country and network owner come from the DB-IP Lite files (KTD7), whose license permits redistribution with attribution. Both paths that could deliver the files, the data bucket and the image registry, are publicly readable, which rules out a source that forbids redistribution.
- A network owner names campus networks reliably and does not name the institution behind home, mobile, VPN or cloud addresses.
- Treating every visitor as if in the EU is the maintainer's choice. No legal review has taken place, and the notice text is not legal advice.
- The explorer draws a default object when it opens, so a visitor who opens the page and selects nothing is not a twins user under R25. Which other interactions count as a selection (R5) is an inference from the explorer's current behavior.
- The work spans two repositories: application code here, and the pod configuration and sealed credentials in `../astrodash-k8s-gitops/apps/astrodash/`.

### Outstanding Questions

Planning resolved the technical questions; the decisions are in Key Technical Decisions. These remain for the SCiMMA operators. None blocks implementation.

- Resolved 2026-11-30: events are written under the database default, `ninety_days` (90 days); R22 now follows the configured days.
- Whether A4 holds a credential that can delete one visitor's events by tag (R18).
- Whether the provided credential can read, which the report command needs (R24), and whether DEV and PROD can hold separate credentials.
- How long backup copies of the database persist, which the privacy notice states (R17).
- Whether the database AstroDash writes to is its own or shared with other SCiMMA writers, which decides whose limits a flood of visitor IDs would hit.

### Sources / Research

- `docs/grounding/usage-metrics-influxdb.md`: quotes with `file:line` pointers for everything below. Untracked when this plan was written.
- `STRATEGY.md`, "Key metrics": the six strategy metrics, two of which need distinct visitors.
- Entry points: `app/astrodash/ui_views.py` (`classify`, `batch_process`, `spectral_twins`, `twins_search`), `app/astrodash/views.py` (`process_spectrum`, `batch_process`), `app/astrodash/urls.py`, `app/astrodash/api_urls.py`.
- Submitted parameters: `ClassifyForm` and `BatchForm` in `app/astrodash/forms.py`; the `params` blob read by `process_spectrum`. The batch form has no model field; its model comes from the session. Classifying by name works through the REST API as well as the form.
- Per-spectrum point in a batch: `app/astrodash/domain/services/batch_processing_service.py`.
- Model and source at the point of success in `classify`: `classification.model_type` and `by_name_lookup`.
- Public explorer: `app/astrodash/templates/astrodash/explorer/_spectral_twins_app.html`. Its only requests are the bundle metadata, byte-range reads of the spectra file, and an optional literature file.
- Sessions and cookies: `app/astrodash_project/settings.py`. `SESSION_COOKIE_AGE` is unset, so the session cookie lasts two weeks and cannot serve as a year-long visitor ID.
- No login on any classify, batch or twins view; `API_AUTHENTICATION` is `AllowAny` in `../astrodash-k8s-gitops/apps/astrodash/values.yaml` with no per-environment override. The REST write routes are gated separately by `ASTRODASH_API_WRITES_ENABLED` in `app/astrodash/views.py`, which defaults to off and is set in neither environment.
- Pod configuration: `../astrodash-k8s-gitops/apps/astrodash/templates/deployment-app.yaml` takes environment from a ConfigMap and a per-environment SealedSecret.
- Ingress: `../astrodash-k8s-gitops/argocd-apps/traefik.yaml` runs Traefik as a DaemonSet on host ports 80 and 443 with no forwarded-header settings.
- No privacy policy, terms or cookie notice exists in `app/*/templates` or `docs/`; `app/requirements.txt` has no InfluxDB, GeoIP or user-agent library.

---

## Planning Contract

**Product Contract preservation:** changed: added one Key Decision (a gated model's event carries its real ID), confirmed by the maintainer during planning. Outstanding Questions were resolved in place or moved to Open Questions below. No other requirement changed.

### Key Technical Decisions

- KTD1. **The app talks to InfluxDB directly over HTTPS with `requests`; no InfluxDB client package is added.** Writes post line protocol to the 1.x-style write endpoint with basic auth and the client certificate; reads use the query endpoint. Implements R19, R20. (session-settled: user-approved -- chosen over the `influxdb-client` 2.x package in synchronous mode and over the legacy `influxdb` 1.x package: the need is one small POST, `requests` is already a dependency with a house pattern, and neither package's Python 3.13 support was confirmed.)
- KTD2. **Events are buffered per request and written after the response is delivered, on Django's `request_finished` signal.** One request produces at most one write. Each write has a connect limit and a read limit, is never retried, and a failed write starts a pause window during which writes are skipped. Implements R19. (session-settled: user-approved -- chosen over a background writer thread inside `app/astrodash/infrastructure/db_threads.py`: no new thread primitive, and a slow InfluxDB can occupy a worker only for one bounded write per pause window.) Research left two workable mechanisms; this is cheap to reverse because it sits behind one module, so no bake-off was run. Known limit: the pause starts only after a failure, so both workers can be inside a slow write at once, and a later request then waits up to one write's limits.
- KTD3. **Event layout: one measurement; tags for environment, event kind, surface, identified flag and visitor ID; everything else as fields.** The visitor ID is a tag because the instance can delete only by tag and time (R18). It is present only on identified events. Timestamps are nanoseconds and strictly increasing within a process, so events that share a tag set are not merged by InfluxDB. Each field name has one declared type across every event kind, surface and environment, because InfluxDB fixes a field's type on first write and rejects a later point that sends another. Implements R2, R15, R18, R20.
- KTD4. **Recording is on only when the URL, database, username, password and environment tag are all set.** A partial configuration turns recording off and logs which variable names are missing, never a value. A certificate path without a key path, or the reverse, also turns it off, and so does a configured certificate or key path whose file is missing. Implements R21.
- KTD5. **The visitor ID is a random value signed with Django's signing and the site secret key, set by the server in an HttpOnly, Secure, SameSite=Lax cookie that lasts 395 days and is not renewed.** The consent choice lives in a second cookie that holds no identifier and has the same lifetime. A value that fails verification is treated as no consent. Implements R11, R12. (session-settled: user-approved -- chosen over a sliding lifetime renewed on each visit: the banner returns about once a year, and 395 days stays under the 400-day cap browsers apply.) Rotating the secret key invalidates every issued ID.
- KTD6. **Exactly one function reads the request's network address.** It returns the right-most entry of the forwarding header, which is the address the ingress proxy saw, and falls back to the socket address. A guard test fails the suite if any other production module reads the address. The function is called only for a request with a verified visitor ID. Implements R9, R13, R14.
- KTD7. **Country and network owner come from the DB-IP Lite Country and ASN files, read locally with the `maxminddb` package and delivered through the existing data manifest.** A missing or unreadable file degrades to empty values with one startup warning. The privacy page carries the attribution the license requires. Implements R13, R14. (session-settled: user-approved -- chosen over MaxMind GeoLite2, whose license needs an account key and deletion of old copies within 30 days, which the public data bucket cannot honor.)
- KTD8. **Browser posts use Django's CSRF protection.** The consent banner is a normal form that works without script, and it puts a CSRF cookie on every page. The explorer receives its report URL and token through the config JSON it already reads, and reports with `fetch` and `keepalive`. Implements R5, R7, R8.
- KTD9. **The report is a management command that reads a period's events and computes every figure in Python.** It prints each figure against the sentence of R24 it fills, then the list of network owners for A3 to judge. Implements R23, R24, R25, R26. (session-settled: user-approved -- chosen over documented query text: InfluxQL cannot count distinct tag values directly, and Python logic can be tested in the suite.)
- KTD10. **Events are recorded from views, at the end of each success path.** Domain services never see the request. The designation that a later FIND TWINS search needs is kept in a session key that starts with `classify_`, as the session-key guard requires. Implements R1, R6.
- KTD11. **The chart keeps usage settings in their own sealed secret per environment, gated by a `usage.enabled` value that defaults to off.** The certificate and key are mounted as files, and the usage variables are set on the web container only, so init containers do not log a partial configuration. Implements R20, R21. (session-settled: user-approved -- chosen over adding keys to the existing `astrodash-secrets`: that would force resealing every existing key.)
- KTD13. **New visitor IDs are capped per worker process per hour, 20 by default.** An accept over the cap sets no cookie, leaves the banner in place and logs a warning. With two workers the worst case stays under 100,000 new IDs in a quarter, which is InfluxDB 1.x's default limit of distinct values per tag; with 90-day retention no more than about a quarter of IDs is held at once. Implements R12. (session-settled: user-approved -- chosen over no limit: a script repeating the accept action could otherwise stop identified recording for every visitor.)
- KTD12. **Usage code logs on its own `astrodash.usage` logger, configured at INFO in Django `LOGGING`.** Research found that INFO lines from `astrodash.*` loggers are probably not emitted today, because no root logger is configured. No log line carries a network address, a credential or an event payload. Implements R14, R21.

### High-Level Technical Design

Components and the direction data moves:

```mermaid
flowchart TB
  V["Views: classify, batch, REST, twins search, selection report"] --> E["Event builder"]
  C["Consent and visitor ID cookies"] --> E
  A["Client address function"] --> L["Network lookup (local DB-IP files)"]
  L --> E
  E --> B["Per-request buffer"]
  B -->|"after the response is delivered"| W["InfluxDB client: one HTTPS POST"]
  W --> I[("SCiMMA InfluxDB")]
  I --> R["Report command"]
```

One request, including the failure path:

```mermaid
sequenceDiagram
  participant Br as Browser
  participant Dj as Django view
  participant Buf as Event buffer
  participant Inf as InfluxDB
  Br->>Dj: POST classify
  Dj->>Buf: add event (identity only with verified consent)
  Dj-->>Br: response
  Note over Dj,Buf: request_finished fires after delivery
  Buf->>Inf: one write, short limits, no retry
  alt write fails or times out
    Buf->>Buf: drop events, log the count, start pause window
  end
```

Event shape (KTD3). Names are directional; the implementer may adjust them.

| Part | Content |
|---|---|
| Measurement | one name for all usage events |
| Tags | environment, event kind (classification, twins selection, twins search), surface (UI or API), identified (yes or no), visitor ID when identified |
| Fields, classification | model type, model ID, source (by name or upload), batch flag, object name as submitted, resolved designation for a by-name lookup, filename, each submitted parameter |
| Fields, twins | dataset, object designation, or an uploaded-spectrum flag for a search |
| Fields, identity | country, network owner, on identified events only |
| Timestamp | nanoseconds, strictly increasing per process |

### Output Structure

```text
app/astrodash/
  core/usage/
    __init__.py
    config.py            recording state from settings (KTD4)
    consent.py           consent and visitor ID cookies (KTD5)
    client_address.py    the one address-reading function (KTD6)
    events.py            event builders, per-request buffer, flush (KTD2)
    report.py            figures from event rows (KTD9)
    context_processors.py consent state for templates
  infrastructure/usage/
    __init__.py
    line_protocol.py     event to line protocol (KTD3)
    influx_client.py     write and query over HTTPS (KTD1)
    network_lookup.py    address to country and network owner (KTD7)
  management/commands/usage_report.py
  templates/astrodash/_consent_banner.html
  templates/astrodash/privacy.html
```

### System-Wide Impact

- **Every request.** Two signal receivers now run on every request Django handles, static files included, so they must cost nearly nothing when the buffer is empty.
- **Every page.** While the banner shows, each page renders a CSRF token, which sets the `csrftoken` cookie for anonymous visitors and makes the response vary by cookie. The explorer page carries a token whether or not the banner shows.
- **Cookies.** Two new first-party cookies join `sessionid` and `csrftoken`. One new session key, prefixed `classify_`, is swept with the rest of the classify namespace.
- **Startup.** `ready()` also runs in the init containers and in every management command. There it logs one line and connects idle receivers; it opens no connection and reads no lookup file.
- **Test suite.** The receivers are connected for every test. With no usage variables set, as in CI, recording is off and existing tests see no change.
- **Worker time.** A flush is bounded by the connect and read limits, a few seconds against the clusters' 300-second worker timeout.
- **Rollouts.** The deployment strategy is `Recreate`. Nothing is buffered across requests, so a rollout loses at most the events of requests in flight.
- **Model gate.** A gated model's ID becomes visible to whoever can read InfluxDB, by the Key Decision that governs R3.
- **REST API.** No response changes. The REST instrumentation stays dormant while the write routes are off.

### Open Questions

**Deferred to implementation**

- How line protocol treats a newline inside a string field on this instance. The encoder replaces newlines with a space, which is safe either way.
- Whether the new selection-report route must be listed in the model-surface gate guard in `app/astrodash/tests/test_no_model_type_literals.py`. It serves the public explorer, which is not gated.
- Where the banner sits so that it clears the fixed footer and the messages toast.
- Whether InfluxDB 1.x's default limit of 100,000 distinct values per tag applies to this instance. KTD13 is sized against it.

**For the maintainer, before recording is enabled**

- The credential check in Operational Notes: it confirms the 1.x-style write and query interface that KTD1 and KTD9 assume.
- Approval of the privacy notice text drafted in U8.

### Risks & Dependencies

| Risk | Effect | Mitigation |
|---|---|---|
| The instance is not a 1.x-style interface, or the proxy forwards writes only | KTD1 or KTD9 must change | Maintainer's credential check before U2 is final; the client is one module |
| The app sees a cluster-internal address instead of the visitor's | Country and network owner are empty on every identified event | First DEV check after U6 and U7 deploy; a fix would be an ingress change, which is hand-applied and needs the maintainer |
| The client certificate expires after a year | Every event is dropped, with only log lines | Renewal date recorded in the operator doc; the monthly report run in Success Criteria notices |
| A slow InfluxDB | One worker of two is held for one bounded write per pause window | KTD2 limits and pause |
| A script repeats the accept action to mint visitor IDs | Researcher figure inflated; past InfluxDB's per-tag limit, events with new visitor IDs are rejected | KTD13 caps issuance; the report lists per-visitor event counts so A3 can see single-burst IDs |
| The gitops checkout is on an unmerged branch that touches the same files | Merge conflict between this MR and the backups MR | Branch from `origin/main`; whichever merges second rebases |
| The secret key is rotated | Every visitor ID is invalidated and the banner returns | Stated in the operator doc |
| The Silk profiler is switched on in a cluster | Silk stores sampled request headers, the forwarding header and the visitor ID cookie included, in Postgres, against R14 | `SILKY_INTERCEPT_PERCENT` stays at 0 in the clusters; the operator doc says so |
| DB-IP changes its license or file format | Lookup stops being refreshable | Files already installed keep working; KTD7 names the alternative considered |

### Documentation / Operational Notes

Rollout order, all before the authentication work reaches PROD:

1. The maintainer runs the credential check: with the provided username, password and client certificate, confirm that the endpoint answers a 1.x-style ping, accepts a query listing retention policies, and accepts one test write to a scratch measurement. The agent supplies the exact commands at handoff.
2. PR1 and PR2 merge. Before U11's manifest commit, the maintainer uploads the two lookup files.
3. The gitops MR merges with recording off.
4. A DEV image containing PR2 is deployed. The maintainer seals the DEV usage secret and sets `usage.enabled` for DEV.
5. The DEV checks in the Verification Contract pass, and the maintainer approves the privacy notice text.
6. The release is tagged and deployed to PROD. The maintainer seals the PROD usage secret and enables recording for PROD.
7. One real PROD event is observed with the report command.

Standing operations: a monthly run of the report command with its InfluxDB extract, yearly renewal of the client certificate, and a refresh of the lookup files when a release is cut.

### Sources & Research

- Instrumentation points and the variables in scope at each: `app/astrodash/ui_views.py` (`classify`, `batch_process`, `twins_search`), `app/astrodash/views.py` (`process_spectrum`, `batch_process`), `app/astrodash/domain/services/batch_processing_service.py`.
- Outbound client pattern and its tests: `app/astrodash/infrastructure/wiserep/client.py`, `app/astrodash/tests/test_wiserep_client.py`.
- Settings patterns and their guard: `app/astrodash/config/settings.py`, `app/astrodash/core/gate_config.py`, `app/astrodash/tests/test_settings_env_binding.py`.
- Signing precedent: `app/astrodash/core/model_access.py`.
- Dispatch guard and what it forbids: `app/astrodash/tests/test_dispatch_posture.py`, `app/astrodash/infrastructure/db_threads.py`.
- Other suite-wide guards a new module can trip: `app/astrodash/tests/test_no_version_literals.py`, `app/astrodash/tests/test_no_osc_references.py`, `app/astrodash/tests/test_no_model_type_literals.py`.
- Explorer selection paths: `app/astrodash/templates/astrodash/explorer/_spectral_twins_app.html`. `updateAll` serves selections, the default on load and redraws alike, so the report call belongs in the individual handlers.
- Site chrome: `app/astrodash/templates/astrodash/base_site.html` is the root template for every page, including the login page.
- Data delivery: `app/entrypoints/astrodash-data.json`, `app/entrypoints/initialize_data.py`, `docs/admin/updating-data-files.md`. The data bucket is readable anonymously.
- Release and deploy flow: `docs/solutions/workflow-issues/astrodash-tag-driven-release-and-deploy-flow.md`.
- Chart patterns: `../astrodash-k8s-gitops/apps/astrodash/values.yaml`, `templates/deployment-app.yaml`, `templates/sealedsecret-dev.yaml`. The clusters run two gunicorn workers with a 300 second timeout.
- SCiMMA's infrastructure code, which is private: InfluxDB is reached from outside its network only through a proxy that requires a client certificate, the standard certificate lasts 365 days, and monthly backups are kept up to a year. The InfluxDB version is not stated there.
- The sibling Blast service writes to its own InfluxDB container, so it is not a precedent for the shared instance.
- External: DB-IP Lite is licensed CC BY 4.0, needs no account, and is released monthly. InfluxDB 1.x and 2.x delete by time range, measurement and tag only, and merge points that share a measurement, tag set and timestamp. Safari caps cookies written by page script at seven days but not cookies set by the server.

---

## Implementation Units

### PR1: Record usage events without identity

Waits on: nothing.

### U1. Usage settings, recording state and startup line

**Goal:** The app knows whether recording is on, says so at startup, and has every setting the writer needs.

**Requirements:** R20, R21; KTD4, KTD12.

**Dependencies:** none.

**Files:**
- Modify: `app/astrodash/config/settings.py`, `app/astrodash/apps.py`, `app/astrodash_project/settings.py`
- Create: `app/astrodash/core/usage/__init__.py`, `app/astrodash/core/usage/config.py`
- Test: `app/astrodash/tests/test_usage_config.py`

**Approach:**
1. Add settings fields for the URL, database, username, password, retention policy, certificate path, key path, environment tag, connect limit, read limit, pause length and the visitor ID cap.
2. Keep the secret fields plain optional strings, so validation cannot fail and echo a value. No field name may start with `web_`, `redis_` or `postgresql_`.
3. `config.py` returns the recording state under KTD4, with the names of any missing variables.
4. `AstroDashConfig.ready()` logs one line on `astrodash.usage`: on, with the environment tag and database, or off, with the reason. It makes no network call.
5. Add the `astrodash.usage` logger at INFO to Django `LOGGING`.

**Patterns to follow:** the WISeREP transport block in `app/astrodash/config/settings.py`; normalization in `app/astrodash/core/gate_config.py`; the `APP_VERSION` line in `app/astrodash/apps.py`.

**Test scenarios:**
- All required variables set: state is on and carries the tag `dev`.
- No variable set: state is off with the reason "not configured" and no warning.
- Only the password missing: state is off, the warning names that variable, and no log line contains another variable's value.
- Environment tag missing: state is off.
- Certificate path set without a key path: state is off.
- Certificate and key paths set but a file missing: state is off, and the warning names the path variable.
- Blank string values count as unset.
- The Django `LOGGING` dict gives `astrodash.usage` an effective level of INFO. This catches what `assertLogs(level="INFO")` alone would mask.
- `ready()` emits the on line and the off line.
- The settings binding guard passes with the new fields.

**Verification:** with no usage variables, the startup log says recording is off; the suite is green.

### U2. Line protocol encoder and InfluxDB client

**Goal:** A tested way to turn events into line protocol and send them, which never raises into its caller.

**Requirements:** R19; KTD1, KTD3.

**Dependencies:** U1.

**Files:**
- Create: `app/astrodash/infrastructure/usage/__init__.py`, `app/astrodash/infrastructure/usage/line_protocol.py`, `app/astrodash/infrastructure/usage/influx_client.py`
- Test: `app/astrodash/tests/test_usage_line_protocol.py`, `app/astrodash/tests/test_usage_influx_client.py`

**Approach:**
1. The encoder writes one line per event, escaping per the InfluxDB 1.x line protocol reference, omitting empty values, and replacing newlines in strings with a space.
2. It takes each field's type from a fixed table of field names (KTD3), never from the value. Every value is coerced to its declared type, and a value that does not fit is omitted.
3. A timestamp source returns strictly increasing nanoseconds within a process.
4. The client posts all lines of a request in one call, with the database, optional retention policy and nanosecond precision, basic auth, and the certificate pair when configured.
5. A write returns success or failure. A connection error, a timeout, an authentication failure or a server error starts the pause window of KTD2. A 400 response means InfluxDB rejected the payload; it is logged with the count and starts no pause.
6. TLS verification stays on; `app/astrodash/tests/test_no_osc_references.py` fails the suite otherwise.
7. Nothing under `infrastructure/usage/` imports Django.

**Patterns to follow:** session construction, timeout tuple and injected session in `app/astrodash/infrastructure/wiserep/client.py`; `FakeSession` and the fake clock in `app/astrodash/tests/test_wiserep_client.py`.

**Test scenarios:**
- A tag value containing a space, a comma and an equals sign is escaped.
- A string field containing a double quote and a backslash is escaped.
- A string field containing a newline produces a single line.
- Integer, float and boolean fields carry their declared line-protocol types.
- The integer 0 and the float 0.5 for one numeric field both encode as floats.
- A value that cannot be coerced to its field's declared type is omitted, and the line stays valid.
- A field whose value is empty is omitted.
- A non-ASCII object name survives as UTF-8.
- One thousand timestamps taken in a loop are all distinct and increasing.
- A 204 response: success, one POST carrying every line, database and precision present, auth present.
- The certificate pair is passed when configured and absent when not.
- A 401 and a 500 response: failure returned, no exception, pause begins.
- A 400 response: failure returned and logged with the count, and no pause begins.
- A connection error and a timeout from the fake session: failure returned, no exception.
- During the pause no network call is made; after it elapses on the fake clock the next write is attempted.
- No log line and no returned error text contains the password.

**Verification:** the two test modules pass without network access.

### U3. Per-request buffer and after-response flush

**Goal:** Any view can record an event without waiting on InfluxDB, and a failed write is visible in the log.

**Requirements:** R19, R20, R21; KTD2.

**Dependencies:** U1, U2.

**Files:**
- Create: `app/astrodash/core/usage/events.py`
- Modify: `app/astrodash/apps.py`
- Test: `app/astrodash/tests/test_usage_events.py`

**Approach:**
1. A record call adds an event to a buffer scoped to the current request, stamped with the environment tag and surface. It does nothing when recording is off.
2. The buffer is cleared on `request_started` and flushed on `request_finished` with one client write.
3. A failed or skipped flush logs one warning that gives the number of events dropped and nothing about their content.
4. The module touches neither the ORM nor any thread primitive.

**Test scenarios:**
- Through the test client, a view that records one event: exactly one write, after the response is built, carrying one line.
- A view that records three events: one write with three lines.
- Recording off: no client is constructed and no write happens.
- The client reports failure: the response is still 200, one warning gives the count 3, and nothing raises.
- Two requests in sequence: the second flush carries only its own events.
- An event left in the buffer by an aborted request is gone when the next request starts.
- The dispatch posture guard passes.

**Verification:** the flush is observed after the response in the test client; the guard suite is green.

### U4. Classification events

**Goal:** Every successful classification on every surface produces the event R3 describes.

**Requirements:** R1, R2, R3, R4; AE4, AE5, AE9; KTD10. The gated-model Key Decision governs the model field.

**Dependencies:** U3.

**Files:**
- Modify: `app/astrodash/ui_views.py`, `app/astrodash/views.py`, `app/astrodash/core/usage/events.py`
- Test: `app/astrodash/tests/test_usage_classification_events.py`

**Approach:**
1. One builder takes the request, the model that ran, the source, the batch flag and the submitted parameters, and records the event.
2. `ui_views.classify` calls it at the end of the success path, after everything that can still fail, with the form values as submitted. The GET path that re-renders a stored result, which is also how plot overlays are applied, records nothing.
3. Both batch views call it once per entry of the returned results that is not an error.
4. `views.process_spectrum` calls it before returning, with each recognized parameter as its own field and the whole submitted `params` object as one JSON string field.
5. Free-form input gets its own string field: the batch form's redshift text is not written under the classify form's numeric redshift field.
6. A by-name event also carries the designation WISeREP resolved, taken from the looked-up spectrum, beside the name as submitted.
7. File contents never reach the builder.

**Patterns to follow:** `gate_fixtures.classify_post`; patching `astrodash.views.API_WRITES_ENABLED`; patching the service locator in the view module.

**Test scenarios:**
- Covers AE1, the identity-free part. A by-name classify through the UI: one event with surface UI, source by name, the designation, the model, and smoothing, wavelength and redshift values as submitted.
- An upload classify: source upload and the filename are recorded, and a marker string placed in the uploaded file appears in no written line.
- A name submitted together with a file: source is upload and the name is still recorded.
- A classification that raises: no event.
- A GET that re-renders a stored result, with and without overlay parameters: no event.
- Covers AE4. A UI batch of ten with two failures: eight events, each batch-flagged, filenames matching the successes.
- A REST batch: the same per-entry rule with surface API.
- Covers AE5. REST `process` with the write switch patched on: one event, surface API, no identity.
- Covers AE9. The client reports failure: the classify page renders its result as usual and a warning is logged.
- A classify in a session scoped to a gated model: the event carries that model's ID.
- A user-uploaded model: its model type and model ID are recorded.
- A classify with a numeric redshift followed by a batch with redshift text never encodes one field name with two types.
- A REST `process` call whose `params` carry a number as a string still encodes that field's declared type.
- A by-name classify submitted as "sn2011fe" records both the submitted name and the resolved designation.
- The session-key guard and the model-literal guard pass.

**Verification:** each surface produces the expected lines against the fake client.

### U5. Twins events

**Goal:** FIND TWINS searches and explorer selections are recorded, and the explorer reports selections only for a visitor's own actions.

**Requirements:** R5, R6; AE6, AE7; KTD8, KTD10.

**Dependencies:** U3, U4.

**Files:**
- Modify: `app/astrodash/ui_views.py`, `app/astrodash/urls.py`, `app/astrodash/core/usage/events.py`, `app/astrodash/templates/astrodash/explorer/_spectral_twins_app.html`
- Test: `app/astrodash/tests/test_usage_twins_events.py`

**Approach:**
1. A successful `classify` stores the resolved designation of a by-name classification under a `classify_`-prefixed session key and clears it otherwise.
2. A successful `twins_search` records a search event with that designation, or flagged as an uploaded spectrum.
3. A new POST route accepts a dataset ID and an object designation. The dataset must be one of `daep_bundle.TWINS_DATASETS`, and the designation a short printable string. A bad report gets a 400 and no event; a good one gets a 204.
4. `spectral_twins` adds the report URL and a CSRF token to the explorer's config JSON.
5. The explorer script gains one report helper, called from the visitor-action handlers only: target, supernova and observation selects, search, latent-plot click, neighbour-row activation, recurrent-object select, and matched-pair selection, which sends one report per object and so records two events.
6. `updateAll`, `init`, the redraw controls and `prefetchSpectrum` do not call it.

**Execution note:** The explorer script has no test harness in this repo. Prove the server route in the suite and check the handlers by hand on DEV.

**Test scenarios:**
- Covers AE7. FIND TWINS after an upload classify: one search event with no designation and the uploaded flag.
- FIND TWINS after a by-name classify: the event carries the designation.
- The refusal for a missing embedding and the 500 path: no event.
- A valid selection POST: 204 and one event with dataset and object.
- Covers AE6, server side. Five valid posts, one object three times and two others once: five events.
- An unknown dataset ID: 400 and no event.
- A designation over the length bound, or with control characters: 400 and no event.
- A POST without a CSRF token, with CSRF checks enforced in the test client: 403 and no event.
- A GET to the route: 405.
- The explorer page HTML carries the report URL and a token in its config JSON.
- The template guard against multi-line template comments passes.

**Verification:** the suite proves the route; on DEV, opening the explorer records nothing, and each listed action records one event.

### PR2: Consent, identity, privacy notice and report

Waits on: PR1, merge order only. It is a separate PR because the maintainer reviews and merges every PR by hand, and the whole change is more than one careful reading can cover in a sitting.

### U6. Client address and network lookup

**Goal:** A request's country and network owner can be found locally, and nothing else in the app can touch the address.

**Requirements:** R13, R14; KTD6, KTD7.

**Dependencies:** U1.

**Files:**
- Create: `app/astrodash/core/usage/client_address.py`, `app/astrodash/infrastructure/usage/network_lookup.py`
- Modify: `app/astrodash/config/settings.py`, `app/requirements.txt`, `app/astrodash/apps.py`
- Test: `app/astrodash/tests/test_usage_network_lookup.py`, `app/astrodash/tests/test_usage_address_posture.py`

**Approach:**
1. Add two path settings for the lookup files, defaulting under the data directory, and the `maxminddb` dependency.
2. The address function follows KTD6.
3. The lookup opens each file once per process on first use and returns a country code and a network owner name. A miss, a private or unparsable address, or an absent file returns empty values.
4. The startup line from U1 also says whether both lookup files are present.
5. The posture test scans production modules for reads of the socket address and the forwarding headers, exempting `client_address.py` and the unused `app/astrodash/core/middleware.py` by path.

**Patterns to follow:** the scanner and its `GuardPatternsTests` in `app/astrodash/tests/test_dispatch_posture.py`.

**Test scenarios:**
- A forwarding header with two entries returns the second.
- A forwarding header with one entry returns it.
- No forwarding header returns the socket address.
- A malformed entry leads to empty lookup values and no exception.
- With fake readers, a known address returns its country and owner.
- A miss and a private address each return empty values.
- Lookup files absent: empty values on every call, one startup warning, no per-request error.
- The posture guard fires on a synthetic module that reads the socket address, and passes on the real tree.
- The `maxminddb` reader imports under the container's Python.

**Verification:** the guard is part of the suite; the lookup returns empty values in a container with no data mount.

### U7. Consent and visitor ID

**Goal:** A visitor can accept, decline and withdraw, and only a verified accept puts identity on their events.

**Requirements:** R9, R10, R11, R12, R13, R15, R16; AE1, AE2, AE3, AE8; KTD5, KTD13.

**Dependencies:** U3, U6.

**Files:**
- Create: `app/astrodash/core/usage/consent.py`
- Modify: `app/astrodash/ui_views.py`, `app/astrodash/urls.py`, `app/astrodash/core/usage/events.py`
- Test: `app/astrodash/tests/test_usage_consent.py`

**Approach:**
1. A POST view takes accept, decline or withdraw with a return path, sets or deletes the two cookies per KTD5, and redirects to the return path only when it is a path on this site.
2. Accept issues a new ID only when the request has no valid one.
3. A submission made by page script gets a 204 with the same cookies and no redirect, so the page the visitor is on stays as it is.
4. New IDs are issued under the cap of KTD13.
5. The record call adds no identity to an API-surface event, whatever cookies the request carries (R15).
6. For a UI event, the record call asks for the request's verified visitor ID. With one, it adds the visitor tag and the lookup result. Without one, it adds neither and makes no lookup.

**Patterns to follow:** signing with a salt in `app/astrodash/core/model_access.py`.

**Test scenarios:**
- Covers AE1. No cookies: the classify event has no identity, the response sets no visitor cookie, and the lookup is never called.
- Accept: the response sets the visitor cookie as HttpOnly, Secure and SameSite=Lax with a 395-day lifetime, sets the consent cookie, and redirects to the return path.
- Covers AE2. After accept, a classify event carries the visitor tag, country and owner, and the request's address appears in no written line and no log line.
- Covers AE3. Classify, accept, classify: the first event has no identity and the second does.
- Covers AE8. Withdraw: the visitor cookie is deleted, the consent cookie records a decline, and the next event has no identity.
- Decline: no visitor cookie is set then or on later requests.
- A tampered visitor cookie is treated as no consent, and its value appears in no written line.
- A cookie signed with a different key is treated the same way.
- Accepting twice keeps the same visitor ID.
- An accept sent by page script returns 204 with both cookies and no redirect.
- A return path that names another host redirects to the index.
- A selection report from a consenting visitor carries the visitor tag.
- A consent POST without a CSRF token is refused.
- An API request with no cookies records an event with no identity.
- An API request that carries a valid visitor cookie records an event with no identity, and the lookup is never called.
- With the cap set to 2, a third accept in the same hour sets no visitor cookie, logs a warning, and leaves the consent state unanswered.
- After the hour passes on a fake clock, an accept issues an ID again.

**Verification:** every Acceptance Example that turns on consent state has a passing test.

### U8. Consent banner and privacy notice page

**Goal:** Every visitor sees the choice and can read the notice, on every page of the site.

**Requirements:** R7, R8, R17, R18; F5; KTD7, KTD8.

**Dependencies:** U7.

**Files:**
- Create: `app/astrodash/core/usage/context_processors.py`, `app/astrodash/templates/astrodash/_consent_banner.html`, `app/astrodash/templates/astrodash/privacy.html`
- Modify: `app/astrodash/templates/astrodash/base_site.html`, `app/astrodash/ui_views.py`, `app/astrodash/urls.py`, `app/astrodash_project/settings.py`
- Test: `app/astrodash/tests/test_usage_banner_and_privacy.py`

**Approach:**
1. A context processor gives templates the consent state: unanswered, accepted or declined.
2. `base_site.html` includes the banner when the state is unanswered, and gains a footer link to the notice.
3. The banner is a form with accept and decline controls of equal weight and a link to the notice. It must not cover the fixed footer or the messages toast, and must not block the page.
4. When script runs, the banner submits the choice in place and removes itself. A classify or batch result exists only in the response that produced it, so a redirect would discard it and the visitor would run it again. The plain form post and redirect remain as the fallback without script.
5. The privacy page states the R17 content, lists the cookies the site sets, offers the control to change the choice, gives the erasure route through the existing support address, and carries the DB-IP attribution.
6. The notice text is a draft for the maintainer's approval. It states the configured retention days, that backup copies can persist up to a year longer, and that compiled figures may be kept longer.

**Patterns to follow:** the `team_members` view, route and template; `app/astrodash/templatetags/astrodash_tags.py` for the support address.

**Test scenarios:**
- With no choice made, the index, classify, batch, twins and login pages each show the banner with both controls and the notice link.
- After accept, and after decline, the banner is absent on those pages.
- The `dash_twins` iframe page shows no banner.
- The privacy page returns 200 and is linked from the footer of each page above.
- The privacy page names the configured retention days, who can read the data, the erasure contact, both cookie names and the DB-IP attribution.
- The privacy page offers withdraw when the state is accepted and accept otherwise.
- An anonymous visitor on the twins page receives a CSRF cookie.
- The template guard passes.

**Verification:** rendered-HTML tests pass; on DEV the banner does not overlap the footer on the classify and explorer pages.

### U9. Report command

**Goal:** A3 fills every blank of the R24 paragraph by running one command.

**Requirements:** R23, R24, R25, R26; AE6, AE10; KTD9.

**Dependencies:** U2, U4, U5, U7.

**Files:**
- Create: `app/astrodash/core/usage/report.py`, `app/astrodash/management/commands/usage_report.py`
- Modify: `app/astrodash/infrastructure/usage/influx_client.py`
- Test: `app/astrodash/tests/test_usage_report.py`

**Approach:**
1. The client gains a query call that returns event rows for a time range and environment.
2. `report.py` is a pure function from rows to figures, each defined by the R it implements.
3. Distinct supernovae for R25 and R26 are counted on `normalize_designation` of the resolved designation and of explorer object names, so spellings of one object count once.
4. The command takes a start and an end date, defaults the environment to PROD, and prints each figure beside the sentence it fills. It labels the researcher figure "estimated" and the institution and country figures "at least", per R23.
5. It then prints the network owners with their visitor counts twice, once for all use and once for twins use, so A3 can fill both institution figures, and each visitor's event count.
6. It reads the same settings as the writer and is run where a credential that can read is configured.

**Test scenarios:**
- Covers AE10. Rows from DEV and PROD: the figures count PROD only.
- Covers AE6. One visitor selecting one object three times and two others once: three unique supernovae and one twins user.
- One object selected by two visitors and searched by name by a third: one unique supernova.
- One designation classified by name five times: the by-name figure is 1 and the classification total is 5.
- Three spellings and one survey alias of one object, all resolved to the same designation: the by-name figure is 1.
- Model shares sum to 100 across the models present, a gated model's ID included.
- The identity share is identified events over all events.
- No identified events: the researcher figure and the share are 0 with no division error.
- Twins use with no identity: the twins researcher figure is 0 and unique supernovae are still counted.
- A visitor from one network who only classifies and a visitor from another who uses twins: the twins owner list names only the second network.
- An empty period: every figure is 0 and nothing errors.
- A failed query: the command exits non-zero with a message that names no credential.

**Verification:** the pure function is covered by the suite; the command runs against the fake client.

### U10. Operator documentation

**Goal:** An operator can enable, check, report on and maintain usage recording from the docs alone.

**Requirements:** R18, R22, R24; Success Criteria.

**Dependencies:** U1 through U9.

**Files:**
- Create: `docs/admin/usage-metrics.md`
- Modify: `docs/admin/updating-data-files.md`, `CLAUDE.md`

**Approach:**
1. `usage-metrics.md` holds the variable table, how to confirm recording is on, the report command, the erasure steps and their dependence on operator privileges, the certificate renewal date, the lookup refresh, the rule that no address or credential is ever logged, and the warning that the Silk profiler must stay off in the clusters.
2. `updating-data-files.md` gains the lookup files.
3. `CLAUDE.md` gains a short note on the usage package, the single address function and the after-response flush.

**Patterns to follow:** `docs/admin/gated-model-access.md`.

**Test scenarios:** Test expectation: none -- documentation only.

**Verification:** each Success Criteria bullet can be carried out from the doc.

### U11. Install the lookup data

**Goal:** Both lookup files are on the data volume in every environment.

**Requirements:** R13; KTD7.

**Dependencies:** U6, and the maintainer's upload of the two files to the data bucket.

**Files:**
- Modify: `app/entrypoints/astrodash-data.json`

**Approach:**
1. The maintainer downloads the current DB-IP Lite Country and ASN files and uploads them under the data prefix.
2. The manifest is regenerated by the procedure in `docs/admin/updating-data-files.md`.

**Test scenarios:** Test expectation: none -- data manifest only.

**Verification:** on DEV the data init step downloads both files and the startup line reports the lookup as present.

### MR3: Chart support in the gitops repo

Waits on: nothing to merge, because recording ships off. Enabling recording in an environment waits on that environment running an image that contains PR2. It is a separate change because it lives in a different repository.

### U12. Chart support for usage recording

**Target repo:** `../astrodash-k8s-gitops`. Paths in this unit are relative to it.

**Goal:** The maintainer can turn recording on per environment by sealing one secret and setting one value.

**Requirements:** R20, R21; KTD11.

**Dependencies:** none to merge; U1 defines the variable names.

**Files:**
- Modify: `apps/astrodash/values.yaml`, `apps/astrodash/values-dev.yaml`, `apps/astrodash/values-prod.yaml`, `apps/astrodash/templates/deployment-app.yaml`
- Create: `apps/astrodash/templates/sealedsecret-usage-dev.yaml`, `apps/astrodash/templates/sealedsecret-usage-prod.yaml`, `docs/usage-metrics-enable.md`
- Modify when present on the base branch: `docs/secret-inventory.md`

**Approach:**
1. `usage.enabled` defaults to false in `values.yaml`, with a `usage` block for the URL, database and retention policy.
2. When enabled, the web container alone receives the usage variables, the environment tag from `.Values.environment`, the username and password from the usage secret, and the certificate and key as mounted files with their paths set.
3. The usage secret's references and its certificate volume are marked optional. A secret that is missing or fails to unseal then leaves recording off under KTD4, where a required reference would stop the web pod from starting after `Recreate` had already stopped the old one.
4. The two sealed-secret templates render only when enabled for their environment. They are committed with placeholders for the maintainer to seal.
5. The runbook covers sealing, enabling DEV first, and the checks that follow.
6. The branch is cut from `origin/main`. The merge request states that it affects no environment until enabled.

**Patterns to follow:** the per-environment conditional in `apps/astrodash/templates/sealedsecret-dev.yaml`; `APP_VERSION` in `apps/astrodash/templates/deployment-app.yaml` for passing a chart value into the pod.

**Test scenarios:**
- Rendering DEV and PROD with `usage.enabled` false: no usage object appears and the web container's environment is unchanged from the base branch.
- Rendering with it true: the usage secret, the mounted certificate and key, and the usage variables appear on the web container.
- Rendering with it true: the init containers carry none of the usage variables.
- Rendering with it true: the usage secret references and the certificate volume carry `optional: true`.
- The DEV secret template does not render for PROD, and the reverse.

**Verification:** the four renderings match the scenarios; no secret value, real or placeholder, appears in the merge request description.

---

## Verification Contract

| Check | How | Applies to |
|---|---|---|
| Full test suite | `docker compose --file docker/docker-compose.yml --file docker/docker-compose.dev.yaml --env-file env/.env.default --env-file env/.env.dev --profile slim_dev exec -T app bash -c 'python manage.py test astrodash.tests users.tests'` | U1 through U9 |
| Formatting | `black` on every changed Python file | U1 through U9 |
| Guard tests | `test_dispatch_posture`, `test_settings_env_binding`, `test_no_model_type_literals`, `test_no_osc_references`, `test_no_version_literals`, and the new `test_usage_address_posture`, all inside the suite | U1 through U9 |
| CI | The GitHub Actions test workflow is green on each PR; "no checks reported" counts as red | PR1, PR2 |
| Chart rendering | `helm template` of `apps/astrodash` with the DEV and the PROD values, each with `usage.enabled` false and true | U12 |
| DEV, recording | With recording enabled on DEV: AE1 through AE4 and AE6 through AE9 observed through the report command or a direct query | U4, U5, U7 |
| DEV, address | A consenting visit from a known network yields that network's owner, which shows the app sees the visitor's address | U6 |
| DEV, explorer | Opening the explorer records nothing; each visitor action in U5 records one event; a redraw records nothing | U5 |
| DEV, banner | The banner clears the footer and the toast on the classify and explorer pages. Answering it on a classify result and on a batch result leaves the result on screen and records no further event | U7, U8 |
| PROD | One real classification is observed as a PROD event after enabling | U12 |

## Definition of Done

- Every unit's test scenarios pass and its verification holds.
- Every R, and every AE that affects implementation, is covered by a unit or named in Scope Boundaries.
- No log line or event contains a network address, and no test fixture contains a real visitor's address; tests use addresses from the ranges reserved for documentation. No log line, event or fixture contains a credential or a sealed value.
- PR1 and PR2 are open on `scimma/astrodash` with green checks. The chart merge request is open on the gitops repo with the four `helm template` renderings reported in its description, because that project runs no pipeline. Merging is the maintainer's.
- The maintainer has the exact commands for the credential check, the upload, the sealing and the enabling steps.
- The privacy notice text is flagged in PR2 as awaiting the maintainer's approval.
- Code from abandoned approaches is removed from the diff.
