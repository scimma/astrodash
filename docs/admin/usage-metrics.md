# Usage Metrics

AstroDash records how it is used so that SCiMMA can report usage figures to
its funding agencies. Each successful classification and each use of the
Spectral Twins explorer becomes one event in SCiMMA's InfluxDB. A
`usage_report` management command turns a period's events into the figures
for SCiMMA's reports.

This page covers turning recording on, checking it, producing the report,
handling an erasure request, and the upkeep recording needs.

## What is recorded

| Event | When | Carries |
|---|---|---|
| `classification` | Each successful classification on the classify page, each classified spectrum of a batch, and each success on the REST `process` and `batch-process` routes | The model, by-name or upload, every submitted parameter, the object name as submitted and the designation WISeREP resolved, the uploaded file's name (never its contents) |
| `twins_search` | Each FIND TWINS search | The designation of a by-name classification, or a flag for an uploaded spectrum |
| `twins_selection` | Each object a visitor selects in the public explorer | The dataset and the object's name |
| `twins_upload` | Each completed search of the public explorer with uploaded spectra | The dataset, the number of spectra uploaded and the number matched; never file names or contents |

Every event is tagged with its environment (`dev` or `prod`), its surface (`ui`
or `api`) and whether it is identified. An event from a browser whose visitor
accepted identification also carries a random visitor ID (a tag) and the
country and network owner of the visitor's network address. The address itself
is never stored, logged or sent outside the cluster: it is looked up in the
local DB-IP files and dropped. API callers are never identified.

Events go to InfluxDB after the response has been sent, in one write per
request. A write is bounded by a 2-second connect and a 3-second read
limit and is never retried. After a failed write, writes are skipped for 60
seconds. Events that cannot be written are dropped, and the pod log says how
many.

## Settings

All are environment variables on the web container. Recording is on only when
the first five are all set; otherwise it is off and the app behaves as before.

| Variable | Required | Purpose |
|---|---|---|
| `ASTRODASH_USAGE_INFLUX_URL` | yes | Base URL of the InfluxDB 1.x HTTP interface. Use `https://`: the password is sent with every request. |
| `ASTRODASH_USAGE_INFLUX_DATABASE` | yes | Database to write to. |
| `ASTRODASH_USAGE_INFLUX_USERNAME` | yes | Basic-auth user. Sealed secret. |
| `ASTRODASH_USAGE_INFLUX_PASSWORD` | yes | Basic-auth password. Sealed secret. |
| `ASTRODASH_USAGE_ENVIRONMENT` | yes | `dev` or `prod`; the chart sets it from `.Values.environment`. |
| `ASTRODASH_USAGE_INFLUX_RETENTION_POLICY` | no | Retention policy to write under; the database default when unset. |
| `ASTRODASH_USAGE_RETENTION_DAYS` | no | How many days that policy keeps events; default 90. It describes the policy and does not set it. The privacy notice states it, and startup warns when the policy differs. |
| `ASTRODASH_USAGE_INFLUX_CERT_PATH` / `ASTRODASH_USAGE_INFLUX_KEY_PATH` | together | Client certificate and key, as mounted files, for SCiMMA's proxy. Setting one without the other, or naming a file that is absent, turns recording off. |
| `ASTRODASH_USAGE_COUNTRY_DB_PATH` / `ASTRODASH_USAGE_ASN_DB_PATH` | no | The DB-IP Lite files; default under `/mnt/astrodash-data/geoip/`. |
| `ASTRODASH_USAGE_VISITOR_ID_CAP_PER_HOUR` | no | New visitor IDs each worker may issue per hour; default 20. |

The chart support and the steps to seal the secret and turn recording on per
environment are in the gitops repository, `docs/usage-metrics-enable.md`.

## Checking the credentials

Before turning recording on, confirm that the credentials reach a 1.x-style
interface. Run these from a machine that holds the client certificate. `curl`
prompts for the password each time, so it does not land in shell history.

```bash
URL=https://influx.example.org        # the endpoint SCiMMA provided
DB=astrodash_usage                    # the database name SCiMMA provided
USER=astrodash-writer                 # the username SCiMMA provided
CERT="--cert client.crt --key client.key"

# 1. Ping: expect "HTTP/1.1 204" and an X-Influxdb-Version header starting 1.
curl -sS -i $CERT -u "$USER" "$URL/ping"

# 2. Query: expect a JSON "results" list naming the retention policies.
curl -sS -G $CERT -u "$USER" "$URL/query" \
  --data-urlencode "q=SHOW RETENTION POLICIES ON \"$DB\""

# 3. Write one test point to a scratch measurement: expect "HTTP/1.1 204".
curl -sS -i -XPOST $CERT -u "$USER" "$URL/write?db=$DB&precision=s" \
  --data-binary 'astrodash_usage_check,environment=check value=1i'
```

If the ping does not answer 204, or the query answers 404, the instance is not a
1.x-style interface and the client needs changing before recording can be
turned on. If the query answers 401 or 403, the credential can write but not
read, and the report command needs a separate credential that can.

## Confirming recording is on

Every process logs one line at startup on the `astrodash.usage` logger:

```bash
kubectl -n astrodash logs deploy/astrodash-web -c web | grep "Usage recording"
```

- `Usage recording is on: environment=prod database=...; network lookup files present` is the healthy state.
- `Usage recording is off: not configured` means no usage variable is set.
- A warning naming `ASTRODASH_USAGE_*` variables means the configuration is
  partial; fix the named ones. No value is ever printed.
- `network lookup files missing` means events are recorded but identified events
  carry no country or network owner until the lookup files are installed.

When recording is on, a second line reports the retention check:

- `Usage retention: policy ninety_days keeps events 90 days, matching
  ASTRODASH_USAGE_RETENTION_DAYS` is the healthy state.
- `Usage retention mismatch: ...` means the policy events are written under
  keeps them for a different time than `ASTRODASH_USAGE_RETENTION_DAYS` says, so
  the privacy notice states the wrong period. Change the setting to match the
  policy, or ask SCiMMA's operators to change the policy.
- `Usage retention could not be checked: ...` means the policy could not be
  read. Recording continues; the reason names the kind of failure. An HTTP 401
  or 403, or a rejected query, usually means the credential can write but not
  read; the report command needs read access too.

The consent banner, the footer's Privacy link and the privacy notice at
`/astrodash/privacy/` appear only while recording is on, so an image with them
can be deployed before the environment is enabled and visitors see none of it
until then. Approve the notice's text before enabling PROD.

Each dropped write logs a warning such as `Dropped 3 usage events: InfluxDB
unreachable (ConnectTimeout)`. A steady stream of these, or `HTTP 401` or `HTTP
403`, usually means the client certificate has expired or the credential was
rotated.

## Producing the report

Run the command in a pod where a credential that can read is configured:

```bash
kubectl -n astrodash exec deploy/astrodash-web -c web -- \
  python manage.py usage_report --start 2026-12-01 --end 2027-01-01
```

`--end` is the day after the last day. `--environment` defaults to `prod`.
Events are kept only `ASTRODASH_USAGE_RETENTION_DAYS` days, so a period that
reaches back further is reported from the events still kept, with a warning
naming the date before which they have been deleted.
The command prints each figure beside the sentence it fills. Then it lists the
network owners of classifying visitors and of Spectral Twins users, each with
its count of distinct visitors. From those lists, judge which owners are
research institutions to fill the two institution blanks. Last, it lists the
event count of each visitor ID. One ID with a very large count is probably a
script, not a researcher.

Read the figures with these limits in mind:

- Researcher, institution and country figures count consenting visitors only,
  and the report prints the share of events that carry an identity next to
  them.
- A researcher is a consenting browser. Someone who uses several browsers or
  clears cookies counts more than once, so the figure is "an estimated".
- A network owner names a campus network reliably, but not the institution
  behind a home, mobile, VPN or cloud address. Institution and country figures
  are "at least".
- The explorer's selection reports are not rate limited, so a script can
  inflate the unique-supernovae figure. Junk names in the output are the sign.

### Monthly runs and yearly figures

Events are deleted after `ASTRODASH_USAGE_RETENTION_DAYS` days, 90 by default,
so the annual report cannot be produced from InfluxDB at the end of the year.
Run the report each month, soon after the month ends, and keep its output. A
recording gap or a falling identity share is then also found while it is at
most a month old.

Monthly counts of classifications, uploads and model shares add up to yearly
ones. Distinct counts do not: a researcher, supernova, country or network seen
in two months appears in both months' figures. A yearly distinct count needs
the underlying values from each month, read straight from InfluxDB while they
are still kept. This saves one month's events as CSV:

```bash
curl -sS -G $CERT -u "$USER" "$URL/query" -H "Accept: application/csv" \
  --data-urlencode "db=$DB" \
  --data-urlencode "chunked=true" \
  --data-urlencode "q=SELECT * FROM \"astrodash_usage\" WHERE \"environment\" = 'prod' AND time >= '2026-12-01T00:00:00Z' AND time < '2027-01-01T00:00:00Z'" \
  > astrodash-usage-prod-2026-12.csv
```

The `visitor` column is the visitor ID, `country` and `network_owner` its
network, and `designation` the supernova a by-name classification resolved.
SCiMMA's reporting staff compile the yearly figures from these monthly files.

Such a file holds visitor IDs, countries and network owners, which the privacy
notice says are deleted after the retention period; it promises only that
"figures compiled from the records" may be kept longer. So keep the extracts
no longer than the retention period, keeping only the figures compiled from
them, or have the notice changed first. An erasure request also covers any
extract still held.

## Erasing a visitor's events

A visitor who withdraws stops being identified, but their earlier events are
kept. To have those events erased, they write to the support address and quote
the visitor ID shown on the site's privacy page. An operator whose InfluxDB
credential may delete then runs:

```bash
curl -sS -XPOST $CERT -u "$ADMIN_USER" "$URL/query" \
  --data-urlencode "db=$DB" \
  --data-urlencode "q=DELETE FROM \"astrodash_usage\" WHERE \"visitor\" = '<visitor-id>'"
```

Whether such a credential exists depends on SCiMMA's operators. The backup
copies SCiMMA keeps of the database are not changed by this. They age out
after up to a year.

## Retention

InfluxDB deletes events when the retention policy they were written under
expires them; AstroDash deletes nothing. SCiMMA's operators control the
policies. On the `astrodash` database the default policy, `ninety_days`, keeps
events 90 days, which is `ASTRODASH_USAGE_RETENTION_DAYS`'s default.

To keep events for a different period, the operators create a policy, for
example:

```sql
CREATE RETENTION POLICY "one_year" ON "astrodash" DURATION 365d REPLICATION 1
```

Then set `ASTRODASH_USAGE_INFLUX_RETENTION_POLICY` to its name (unless it is
the default) and `ASTRODASH_USAGE_RETENTION_DAYS` to its length in days, so the
privacy notice states it. Startup warns if the two disagree. Events already
written stay under the policy they were written under.

InfluxDB deletes a whole shard group at once, after the group's last moment
passes the policy's duration, so an event can outlive the policy by up to one
shard-group length (a day for `ninety_days`). The notice therefore says
"about".

## Upkeep

- **Client certificate.** SCiMMA's standard client certificate lasts 365 days.
  Record its expiry date here when it is issued, renew it before then, and
  re-seal the usage secret. An expired certificate drops every event.
  Current certificate expires: _not yet recorded_.
- **Lookup files.** DB-IP publishes the Lite files monthly. Refresh them when a
  release is cut: download the current `dbip-country-lite` and `dbip-asn-lite`
  MMDB files and follow [Updating Astrodash Data Files](updating-data-files.md).
  Files already installed keep working if a refresh is missed.
- **Secret key.** Visitor IDs are signed with `SECRET_KEY`. Rotating it
  invalidates every issued ID, and every visitor sees the banner again.
- **Silk profiler.** Keep `SILKY_INTERCEPT_PERCENT` at 0 in the clusters. Silk
  stores sampled request headers in Postgres, including the forwarding header
  that carries the visitor's address and the visitor ID cookie.
- **Logs.** No usage log line carries a network address, a credential or an
  event's content. Keep it that way in any change: the address is read in one
  function only (`astrodash.core.usage.client_address`), and a test fails the
  suite if anything else reads it.
- **API rate limiter.** The same function is the address's one other use: the
  REST API's rate limiter keys a per-minute counter in Redis on an HMAC of the
  address (an IPv6 address reduced to its /64), derived from `SECRET_KEY`. The
  counter expires when its minute ends, so a caller's hash is held for one
  minute at most, and Redis keeps nothing on disk. Rotating `SECRET_KEY` only
  resets the counters. The privacy notice describes this use.
