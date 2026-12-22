# Estimate Redshift

Estimate the redshift for a given spectrum and SN type/age via template matching and cross-correlation.

## Endpoint

```text
POST /api/v1/estimate-redshift
```

## Description

Estimates the redshift of an input spectrum using template matching for a specified SN type and age bin.

## Request

### Content-Type

```text
multipart/form-data
```

### Form Fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `file` | File | Yes | Spectrum file (.dat, .txt, .lnw) |
| `sn_type` | String | Yes | SN type (e.g., "Ia") |
| `age_bin` | String | Yes | Age bin (e.g., "2 to 6") |

## Response

### Success Response

**Status Code:** `200 OK`

```json
{
  "estimated_redshift": 0.123,
  "estimated_redshift_error": 0.005,
  "message": "Redshift estimated successfully using DASH templates"
}
```

This shape is provisional. When no redshift can be estimated, the answer is a
refusal (`422 redshift_not_estimated`), not a `200` with nulls.

## Example

### Python

```python
import requests

files = {'file': open('spectrum.dat', 'rb')}
data = {'sn_type': 'Ia', 'age_bin': '2 to 6'}
response = requests.post('http://localhost:8000/api/v1/estimate-redshift', files=files, data=data)
print(response.json())
```

### cURL

```bash
curl -X POST "http://localhost:8000/api/v1/estimate-redshift" \
  -F "file=@spectrum.dat" \
  -F "sn_type=Ia" \
  -F "age_bin=2 to 6"
```

## Notes

- Use `/api/v1/analysis-options` to get valid SN types and age bins.
- Redshift shares the per-address rate limit, the concurrency cap and the
  byte cap with classification; see [Security](../security.md). A spectrum you
  submit is not stored after its answer is returned.

## Common Errors

Refusals follow the agent response contract; see [Error Model](../errors.md).

| Status | Code | When |
|---|---|---|
| 400 | `invalid_parameter` | `file`, `sn_type` or `age_bin` is missing, or no DASH templates exist for that `sn_type` and `age_bin` (see `/analysis-options`); `param` names it |
| 403 | `not_available` | Classification over the API is switched off on this deployment |
| 411, 413 | `length_required`, `payload_too_large` | No `Content-Length`, or a body over the byte cap |
| 422 | `invalid_spectrum` | The file is not UTF-8 text or holds no readable spectrum |
| 422 | `redshift_not_estimated` | No redshift could be estimated for this spectrum, type and age |
| 429 | `rate_limited` | Over this address's allowance for the minute |
| 500 | `internal_error` | The estimate failed on the server |
| 503 | `busy`, `service_unavailable` | At capacity, or the limiter is unavailable |
