---
name: AstroDash
last_updated: 2026-12-21
---

# AstroDash Strategy

## Purpose

An astronomer triaging a night's alerts has few spectra to work with, and
those few arrive scattered across TNS, WISeREP and follow-up programs. A
classifier's raw output is not something an agent can safely act on: it
carries no calibration, no refusal and no record of where it came from. For
researchers without ML or software expertise, the same classifiers also sit
out of reach behind local installs and GPU setup.

## Positioning

AstroDash returns classifications that an agent or a researcher can act on
with nothing to install. Each one carries a calibrated probability where the
model has one and says plainly when it doesn't, and carries caveats, refusals
and provenance under a contract shared with the other SCiMMA tools. AstroDash
keeps the model library current and measures which models perform best, so
neither the astronomer nor their agent has to keep track of that.

## Users

**Primary:** An astronomer triaging a night's alerts, usually through an
agent. They use AstroDash to classify the spectra that exist: public spectra
of candidates and follow-up spectra of shortlisted objects. That lets them
confirm or drop objects faster than they could by hand.

**Secondary:** A researcher who wants to drop a single spectrum into a web
page and get a classification, with no ML expertise, no software expertise,
and nothing to install.

## Boundaries

- AstroDash does not rank objects for follow-up; ranking belongs to the agent
  layer.
- AstroDash stays spectra-only; classification from photometry belongs to
  SELDON and the brokers.

_Resist a change when:_ it would have AstroDash decide which objects to follow
up, or answer about an object without a spectrum.

## Key metrics

- **Classifications by surface** - weekly count of successful classifications,
  split into web, REST API and agent (MCP); InfluxDB usage events (`surface`
  tag; no MCP surface yet)
- **Returning callers** - fraction of a week's users and agent clients who also
  used AstroDash in an earlier week; InfluxDB for consented web visitors,
  agent clients need a per-client identity first
- **Model performance on new spectra** - per model, macro precision and recall
  and calibration on the monthly WISeREP set; the leaderboard (calibration not
  yet measured)
- **Time to classify a new public spectrum** - median hours from a spectrum
  appearing on TNS or WISeREP to AstroDash having classified it; not measured
  yet
- **Citations in published papers** - quarterly count of peer-reviewed papers
  citing AstroDash for a classification

## Tracks

### Agent surfaces

How the primary user's agent reaches AstroDash: the MCP server, the REST API,
the agent response contract shared with Crossmatch and SELDON, sign-in for
heavier tools, integrations such as Blast, and handling an agent's batch of
spectra without tying up the web service.

_Why it serves the approach:_ it is the delivery channel for answers an agent
can act on, and it is what makes zero-install true for an agent. When it
competes with Web experience for effort, it wins by default.

### Spectrum intake

Finding new public spectra on TNS and WISeREP, and follow-up spectra of
shortlisted objects, and classifying them without anyone uploading a file.

_Why it serves the approach:_ it addresses the scattered-spectra problem
directly.

### Model library and evaluation

Adding, retiring and maintaining classifiers, community TorchScript models
included, and including models that need a GPU to answer in time; and scoring
each one on new spectra for accuracy and calibration.

_Why it serves the approach:_ it keeps the promise that AstroDash tracks which
models perform best, so nobody else has to, and it is where calibrated
probabilities come from.

### Web experience

The single-spectrum flow, batch upload, spectral twins and redshift estimation,
for the secondary user.

_Why it serves the approach:_ it keeps zero-install, no-expertise
classification for researchers working by hand.
