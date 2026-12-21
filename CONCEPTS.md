# Concepts

> Shared domain vocabulary for this project — entities, named processes, and status concepts with project-specific meaning. Seeded with core domain vocabulary, then accretes as ce-compound captures and refreshes learnings; direct edits are fine. Glossary only, not a spec or catch-all.

### Release tag
A version tag pushed to the canonical repository that builds the image PROD is promoted to; the same commit has normally been tested on DEV under a **DEV tag** first.

Pushing the tag only builds an image. Nothing is deployed until an environment's chart values are changed to name that tag and the change is merged and reconciled.

### DEV tag
A tag that builds a numbered test image of an upcoming **Release tag**'s version for DEV, one number per attempt; PROD never runs a DEV-tag image.

### Data manifest
The list of external data files an image expects on its data volume, each pinned to a specific stored version and baked into the image itself.

A release's new or changed data reaches a cluster only when that image starts and fetches what its manifest names. Data is never copied onto the volume by hand, so checking a release's data means checking its manifest against the object store.
