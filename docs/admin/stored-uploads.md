# Stored Uploads Report

AstroDash no longer keeps the spectra that users upload. Uploads made before
that change were stored in three places:

1. **Files** under `spectra/` in the storage directory
   (`ASTRODASH_STORAGE_DIR`, `/mnt/astrodash-data` by default), one JSON file
   per upload. The 779 files the data manifest names under `spectra/` are
   shipped data, not uploads, and the report counts them separately.
2. **Rows** in the `astrodash_spectra` table with no source spectrum id. A row
   for a spectrum fetched by object name has a source id and is not an upload.
3. **Sessions** (the `django_session` table) that hold the file bytes
   (`classify_uploaded_file` with `content_b64`) or the processed arrays
   (`classify_processed`) for the classify page's re-run.

The report counts all three and changes nothing. Whether to delete any of it
is a separate decision.

## Running the report

In a cluster:

```bash
kubectl -n astrodash exec deploy/astrodash-web -c web -- python manage.py report_stored_uploads
```

Locally, from the repository root:

```bash
docker compose --file docker/docker-compose.yml --file docker/docker-compose.dev.yaml \
  --env-file env/.env.default --env-file env/.env.dev --profile slim_dev \
  exec -T app python manage.py report_stored_uploads
```

For each place the report prints a count, a total size in bytes and a date
range. Dates are file modification time, row `created_at` and session
`expire_date`. It prints no file name, session key, object designation or
content. A session that cannot be decoded (a bad signature or corrupt data) is
counted separately, because its contents are unknown. A missing `spectra/`
directory is reported rather than treated as an error.

## Other copies

Backups, restores from older dumps and the volumes of a shelved cluster hold
the same data. The report sees only the running deployment's volume and
database, so check those copies separately.
