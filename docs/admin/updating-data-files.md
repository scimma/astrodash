# Updating Astrodash Data Files

This guide walks through the process of adding new data files or updating
existing data files that are downloaded from the Jetstream2 S3 bucket during
container initialization.

## Overview

Astrodash data files are stored in an S3-compatible bucket on Jetstream2 and
downloaded to `/mnt/astrodash-data/` when the application container starts. A
JSON manifest (`app/entrypoints/astrodash-data.json`) tracks the files, their
versions, and etag checksums. When the container starts, the initialization
script compares local files against the manifest and downloads any that are
missing or have changed.

### Data file categories

| Category | S3 path prefix | Local path | Description |
|----------|---------------|------------|-------------|
| Pre-trained models | `init/data/pre_trained_models/` | `/mnt/astrodash-data/pre_trained_models/` | PyTorch models for the DASH, 1D CNN, and latent classifiers, plus the retired Transformer's weights (kept so results it produced still render) |
| Spectra | `init/data/spectra/` | `/mnt/astrodash-data/spectra/` | JSON spectrum example files |
| Explorer | `init/data/explorer/` | `/mnt/astrodash-data/explorer/` | Spectral twins embeddings, PCA, and UMAP data; the DAEP twins bundles under `daep/`, `daep_observer_frame/` and `daep_multi_object/`, and the literature-phase catalog under `daep_literature/` (see [Publishing a DAEP spectral twins bundle](#publishing-a-daep-spectral-twins-bundle)) |
| User models | `init/data/user_models/` | `/mnt/astrodash-data/user_models/` | User-uploaded trained models |
| Network lookup | `init/data/geoip/` | `/mnt/astrodash-data/geoip/` | DB-IP Lite country and ASN files (`dbip-country-lite.mmdb`, `dbip-asn-lite.mmdb`) that turn a consenting visitor's address into a country and a network owner for usage metrics (see [Usage Metrics](usage-metrics.md)) |

### S3 bucket configuration

| Setting | Value |
|---------|-------|
| Endpoint | `https://js2.jetstream-cloud.org:8001` |
| Bucket | `astrodash` |
| Root path | `init/data/` |
| Read access | Anonymous (no credentials required) |
| Write access | Requires credentials (`ASTRODASH_S3_ACCESS_KEY_ID` and `ASTRODASH_S3_SECRET_ACCESS_KEY`) |

## Prerequisites

- The MinIO client (`mc`) installed and configured with an alias for the
  Jetstream2 S3 endpoint (referred to as `js-blast` below)
- Write credentials for the `astrodash` S3 bucket
- A running Docker Compose environment or access to the application container
  (for regenerating the manifest)
- Access to the Kubernetes clusters (for forcing re-downloads in dev and prod)

## Step 1: Upload files to S3

### Adding new files

Upload the new files to the appropriate path under `init/data/` in the
`astrodash` bucket:

```bash
mc cp /path/to/new/file1 /path/to/new/file2 \
  js-blast/astrodash/init/data/<category>/
```

For example, to add new explorer data files:

```bash
mc cp /path/to/new_embeddings.npy /path/to/new_payload.json \
  js-blast/astrodash/init/data/explorer/
```

To add or refresh the network lookup files, download the current DB-IP Lite
"IP to Country" and "IP to ASN" databases in MMDB format from
<https://db-ip.com/db/lite.php>, decompress them, and upload them under the
names the app expects:

```bash
gunzip dbip-country-lite-*.mmdb.gz dbip-asn-lite-*.mmdb.gz
cp dbip-country-lite-*.mmdb dbip-country-lite.mmdb
cp dbip-asn-lite-*.mmdb dbip-asn-lite.mmdb
mc cp dbip-country-lite.mmdb dbip-asn-lite.mmdb \
  js-blast/astrodash/init/data/geoip/
```

The licence (CC BY 4.0) allows the files in the public bucket and image, and
requires the attribution the privacy page carries. Refresh them when a release
is cut; DB-IP publishes new files monthly.

### Updating existing files

Upload the replacement files to the same path. The S3 bucket uses versioning,
so the old version is retained but the new version becomes the latest:

```bash
mc cp /path/to/updated_model.pth \
  js-blast/astrodash/init/data/pre_trained_models/dash/pytorch_model.pth
```

### Verify the upload

List the uploaded files to confirm they are in place:

```bash
mc ls js-blast/astrodash/init/data/<category>/
```

## Step 2: Regenerate the manifest

The manifest must be regenerated from the S3 bucket contents so that the
initialization script knows about the new or updated files.

Run the manifest command inside the application container. If you have a
running Docker Compose environment:

```bash
docker exec <app-container-name> python entrypoints/initialize_data.py manifest
```

For example:

```bash
docker exec astrodash-dev-app-1 python entrypoints/initialize_data.py manifest
```

Then copy the updated manifest from the container to the host:

```bash
docker cp <app-container-name>:/app/entrypoints/astrodash-data.json \
  app/entrypoints/astrodash-data.json
```

If you do not have a running container but have the `minio` Python package
installed locally:

```bash
cd app
ASTRODASH_S3_ENDPOINT_URL=https://js2.jetstream-cloud.org:8001 \
ASTRODASH_S3_ACCESS_KEY_ID=<your-access-key> \
ASTRODASH_S3_SECRET_ACCESS_KEY=<your-secret-key> \
ASTRODASH_S3_BUCKET=astrodash \
python entrypoints/initialize_data.py manifest
```

## Step 3: Verify the manifest

Confirm that the manifest contains entries for the new or updated files:

```bash
grep '<filename>' app/entrypoints/astrodash-data.json
```

Each entry should include the file path, version ID, etag, and size:

```json
{
  "path": "explorer/dash_twins_embeddings.npy",
  "version_id": "alzVOKhe8vKa3B-tGx9CMZmA59zwN9J",
  "etag": "21a135a84bcdb98aa1ffb655d5cbdaca",
  "size": 15630464
}
```

## Step 4: Commit the updated manifest and merge it

Commit the manifest on a branch, push the branch to your fork, and open a pull
request against `scimma/astrodash`:

```bash
git switch -c chore/<description-of-changes>
git add app/entrypoints/astrodash-data.json
git commit -m "chore: update data manifest for <description of changes>"
git push <your-fork-remote> chore/<description-of-changes>
```

Build the image (Step 5) from the merge commit on `main`.

## Step 5: Build and push a new container image

The updated manifest is baked into the container image, so a new image must be
built and pushed for the changes to take effect.

### Option A: Trigger the GitHub Actions workflow

Create a version tag on the merge commit and push it to `scimma/astrodash`
(the `upstream` remote), where the workflow runs:

```bash
git tag dev<N>-v<X.Y.Z> <merge-commit>
git push upstream dev<N>-v<X.Y.Z>
```

The GitHub Actions workflow will build the image and push it to the GitLab
Container Registry. Its tag filter accepts a single digit after `dev`, so use
`dev1` to `dev9` for each version; a `dev10-` tag does not build.

### Option B: Build and push manually

```bash
docker build -t registry.gitlab.com/ncsa-caps-rse/astrodash-k8s-gitops:<tag> \
  -f app/Dockerfile app/
docker push registry.gitlab.com/ncsa-caps-rse/astrodash-k8s-gitops:<tag>
```

## Step 6: Update the local Docker Compose environment

If you are running a local Docker Compose development environment, the data
files are stored in a Docker volume that persists across container restarts.

### Force re-download of data files

Stop the containers, remove the data volume, and restart:

```bash
bash run/astrodashctl <profile> down
docker volume rm astrodash-data
bash run/astrodashctl <profile> up
```

The containers will re-download all data files from S3 on the next start.

Alternatively, if you only want to re-download changed files without removing
the entire volume, exec into the running container and run the download
command:

```bash
docker exec <app-container-name> python entrypoints/initialize_data.py download
```

The initialization script compares local etags against the manifest and only
re-downloads files that have changed.

## Step 7: Update the Kubernetes environments

### Update the image tag in the GitOps repo

If you built a new image with a new tag, change the image tag in the
appropriate values file in the `astrodash-k8s-gitops` repository. Do not commit
to its `main` directly: whatever reaches `main` is deployed. Make the change on
a branch and land it by merge request, which the maintainer merges.

For dev:

```bash
cd /path/to/astrodash-k8s-gitops
git switch main
git pull --ff-only origin main
git switch -c chore/dev-image-<new-tag>
# Edit apps/astrodash/values-dev.yaml: change image.tag to <new-tag>
git add apps/astrodash/values-dev.yaml
git commit -m "chore: update dev image tag to <new-tag>"
git push origin chore/dev-image-<new-tag>
```

For prod, the same with `values-prod.yaml` and a `chore/prod-image-<new-tag>`
branch.

Then open a merge request from that branch into `main` in the GitLab web UI.
The gitops project runs no pipeline, so the MR shows no checks; put the
`helm template` output diff for the environment in its description. (An agent
using the machine account pushes the branch to its fork and opens the MR with
`glab` instead.)

After the merge, ArgoCD syncs within a few minutes and deploys pods with the
new image. A merged MR is not yet deployed: confirm the new tag in the site
footer. The web Deployment uses the `Recreate` strategy, so the site is down
while the old pod stops and the new one starts. The new pod's init container
compares the local data files against the updated manifest and downloads any
new or changed files before the web container starts, so a release that adds
large data files has a longer outage.

### Force re-download with the same image tag

If the image tag has not changed (e.g., you are using a moving tag like
`dev2-v1.0.0`), ArgoCD will not detect a change. Force a rollout restart to
pull the new image and re-run the init containers:

**Dev cluster:**

```bash
KUBECONFIG=/path/to/kubeconfig.dev \
  kubectl rollout restart deployment astrodash-web -n astrodash
```

**Prod cluster:**

```bash
KUBECONFIG=/path/to/kubeconfig.prod \
  kubectl rollout restart deployment astrodash-web -n astrodash
```

The new pod's init container (`init-data`) will run the download script. Since
the data PVC persists, only files with changed etags will be re-downloaded.

### Delete the data PVC to force a full re-download

If you need to force a complete re-download of all files (e.g., to remove
deleted files from the local volume):

```bash
KUBECONFIG=/path/to/kubeconfig.<env> \
  kubectl delete pvc astrodash-data -n astrodash
```

Then restart the deployment:

```bash
KUBECONFIG=/path/to/kubeconfig.<env> \
  kubectl rollout restart deployment astrodash-web -n astrodash
```

A new PVC will be provisioned automatically and all files will be downloaded
fresh.

## Troubleshooting

### Check init container logs

To see if files were downloaded during container startup:

```bash
# Docker Compose
docker logs <app-container-name> 2>&1 | grep -i "download\|integrity"

# Kubernetes
KUBECONFIG=/path/to/kubeconfig.<env> \
  kubectl logs -n astrodash -l component=web -c init-data
```

### Verify data files in a running container

```bash
# Docker Compose
docker exec <app-container-name> ls /mnt/astrodash-data/<category>/

# Kubernetes
KUBECONFIG=/path/to/kubeconfig.<env> \
  kubectl exec -n astrodash deployment/astrodash-web -c web -- \
  ls /mnt/astrodash-data/<category>/
```

### Run integrity verification without downloading

```bash
docker exec <app-container-name> python entrypoints/initialize_data.py verify
```

This checks all local files against the manifest and exits with code 1 if any
files are missing or have mismatched checksums.

## Publishing a DAEP spectral twins bundle

The Spectral Twins (DAEP) explorer at `/astrodash/twins/` reads a bundle that
Henna Abunemeh's pipeline generates: `data_meta.json`, `data_spectra.bin`, and
`latent_raw_z_best.npz` from one training run's output directory. Those files
carry no format version, so a delivery is never uploaded as-is. Prepare it
first:

```bash
docker cp /path/to/delivery/. <app-container-name>:/tmp/delivery/
docker exec <app-container-name> python manage.py prepare_twins_bundle \
  /tmp/delivery --out /tmp/twins_bundle \
  --encoder /mnt/astrodash-data/pre_trained_models/latent/z/encoder.pt
docker cp <app-container-name>:/tmp/twins_bundle ./twins_bundle
```

The command checks that the metadata and spectra file agree, that the latents
reproduce the stored twin distances, and then writes two directories:

| Directory | S3 path | Contents | Served to browsers |
|-----------|---------|----------|--------------------|
| `daep/` | `init/data/explorer/daep/` | `bundle.json` (the descriptor the page checks), `data_meta.json`, its `.gz` copy, `data_spectra.bin` | Yes, under `/astrodash/twins-data/` |
| `daep_server/` | `init/data/explorer/daep_server/` | `reference_latents.npy`, `reference_index.npz` | No |

Upload both with `mc cp --recursive`, then continue from
[Step 2](#step-2-regenerate-the-manifest). The page and the twins service
detect a bundle whose files do not match its descriptor, so always upload
everything one preparation run produced together.

### The explorer's datasets

The explorer offers three datasets, chosen with the page's `dataset` query
parameter. Each is a bundle prepared as above, with its own directory,
setting and URL prefix:

| Dataset (`?dataset=`) | S3 path | Setting (`ASTRODASH_` env var) | Served under |
|-----------------------|---------|--------------------------------|--------------|
| Rest-Frame (`rest_frame`, the default) | `init/data/explorer/daep/` | `DAEP_TWINS_BUNDLE_DIR` | `/astrodash/twins-data/` |
| Observer-Frame (`observer_frame`) | `init/data/explorer/daep_observer_frame/` | `DAEP_TWINS_OBSERVER_FRAME_DIR` | `/astrodash/twins-data/observer_frame/` |
| Multi-Object (`multi_object_rest`) | `init/data/explorer/daep_multi_object/` | `DAEP_TWINS_MULTI_OBJECT_DIR` | `/astrodash/twins-data/multi_object_rest/` |

The labels shown in the selector are "Rest-Frame", "Observer-Frame" and
"Multi-Object". A dataset whose files are missing is shown in the selector as
"(data missing)".

### Uploaded-spectrum search: encoders and server latents

Visitors can upload their own spectra and search any dataset for their twins.
That needs, per dataset, the encoder checkpoint that produced the bundle's
latents and the bundle's server directory:

| Dataset | Encoder (S3 path under `init/data/`; setting) | Server directory (S3 path; setting) |
|---------|-----------------------------------------------|-------------------------------------|
| `rest_frame` | `pre_trained_models/latent/z/encoder.pt`; `DAEP_TWINS_ENCODER_PATH` | `explorer/daep_server/`; `DAEP_TWINS_SERVER_DIR` |
| `observer_frame` | `pre_trained_models/daep_twins/observer_frame/encoder.pt`; `DAEP_TWINS_OBSERVER_FRAME_ENCODER_PATH` | `explorer/daep_observer_frame_server/`; `DAEP_TWINS_OBSERVER_FRAME_SERVER_DIR` |
| `multi_object_rest` | `pre_trained_models/daep_twins/multi_object_rest/encoder.pt`; `DAEP_TWINS_MULTI_OBJECT_ENCODER_PATH` | `explorer/daep_multi_object_server/`; `DAEP_TWINS_MULTI_OBJECT_SERVER_DIR` |

The encoder is the run's `best_ckpt.pt`, renamed. It is loaded weights-only,
so a checkpoint that needs full unpickling is refused; check a new one with
`torch.load(path, map_location="cpu", weights_only=True)` before uploading.

Build a server directory against the bundle the explorer already serves, so
its rows line up with the public bundle: copy that bundle's `data_meta.json`
and `data_spectra.bin` from the bucket into a source directory, add the run's
`latent_raw_z_best.npz`, and run `prepare_twins_bundle --encoder <encoder>`
on it. The `bundle_id` in the new `bundle.json` must equal the deployed
descriptor's; if it differs, or the twin-distance check fails, the latents do
not belong to that bundle and must not be published. Upload only the
`daep_server/` output, to the server path above. A dataset whose encoder or
server directory is missing, or whose server latents came from a different
bundle, answers uploads with an error while the rest of the explorer keeps
working.

### The literature-phase catalog

The explorer's literature-phase column comes from `literature_phases.json`, a
JSON object keyed by normalized object name and observation time, each value
the reviewed six fields
`[phase_days, source_url, citation, doi, peak_mjd, peak_band]`. It is shared
by all datasets and is optional: without it every phase cell reads N/A.

Edit it with the catalog tool in `app/twins_pipeline/`, inside the app
container. It never guesses phases or rewrites fields you did not change, and
it writes the edited catalog to a separate file for review:

```bash
python -m twins_pipeline validate --catalog literature_phases.json
python -m twins_pipeline export-csv --catalog literature_phases.json \
  --output /tmp/twins_literature_review.csv
# edit value_json for the rows to change, keeping all six positions
python -m twins_pipeline update --catalog literature_phases.json \
  --csv /tmp/twins_literature_review.csv --output literature_phases.updated.json
diff <(python -m json.tool literature_phases.json) \
  <(python -m json.tool literature_phases.updated.json)
```

Publish the reviewed file with a gzip copy beside it, which browsers that
accept gzip receive instead:

```bash
cp literature_phases.updated.json literature_phases.json
gzip -9 -n -k -f literature_phases.json
mc cp literature_phases.json literature_phases.json.gz \
  js-blast/astrodash/init/data/explorer/daep_literature/
```

After a release, `python -m twins_pipeline check-live --url <site>/astrodash/twins-data/literature/literature_phases.json`
compares the served catalog with a local copy.

The catalog is installed like any other data file, so an update also follows
the manifest-plus-image path from [Step 2](#step-2-regenerate-the-manifest).

Never replace bundle files on a running deployment's volume without
restarting the pod. The app indexes the bundle when each worker starts and
caches file sizes and ETags, so a file swapped underneath it is served with
stale range headers. A normal release (new image tag) restarts the pod.
