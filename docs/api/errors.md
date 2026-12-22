# Error Model

AstroDash's classification, redshift, batch and model-management routes answer
every refusal and error in the shape of the
[SCiMMA agent response contract](https://github.com/scimma/agent-response-contract)
(version 1.0), which Crossmatch and SELDON also follow. The reference-data GET
routes (templates, line lists, models, analysis options) still answer with
`{"detail": "..."}` for now.

## Response shape

```json
{
  "code": "invalid_parameter",
  "message": "modelType is required.",
  "retryable": false,
  "param": "params.modelType"
}
```

| Member | Always | Meaning |
|---|---|---|
| `code` | yes | A fixed snake_case code to branch on. A published code never changes meaning. |
| `message` | yes | A reason a person can read. It can change between releases; do not parse it. |
| `retryable` | yes | `true` when the same request can succeed later without change. |
| `param` | no | The one request parameter at fault, such as `params.modelType` or `file`. |
| `retry_after_seconds` | no | Whole seconds to wait. Sent with the `Retry-After` header, which has the same value. |
| `objects` | no | For `ambiguous_designation` only: the objects the name matched, each with `designation`, `object_type` and `redshift`. |

An unexpected failure answers `500 internal_error` with a fixed message; the
cause goes only to the service's log.

## Codes

| Code | Status | Retryable | Meaning |
|---|---|---|---|
| `invalid_parameter` | 400 | no | A parameter is missing, malformed or out of range; `param` names it. |
| `unsupported_parameter` | 400 | no | A `params` key the route does not accept. It is refused, not ignored. |
| `invalid_spectrum` | 400, 422 | no | The spectrum could not be read or classified as sent or fetched. |
| `sign_in_required` | 401 | no | Model upload, update and delete need a signed-in account, which AstroDash does not offer yet. |
| `not_available` | 403 | no | Classification over the API is switched off on this deployment, or the route (batch) is not available yet. |
| `not_found` | 404 | no | No API route answers this path. |
| `no_eligible_spectrum` | 404 | no | The object was found, but none of its spectra is public, of the object itself, and classifiable. |
| `method_not_allowed` | 405 | no | The method is not supported on this path; `Allow` lists the one that is. |
| `ambiguous_designation` | 409 | no | The object name matches more than one object; `objects` lists them. |
| `length_required` | 411 | no | The request has no `Content-Length`. |
| `payload_too_large` | 413 | no | The request body is over the byte cap; the message names it. |
| `redshift_not_estimated` | 422 | no | No redshift could be estimated for this spectrum, type and age. |
| `rate_limited` | 429 | yes | This address has used its allowance for the current minute. |
| `internal_error` | 500 | no | The service failed. |
| `source_incomplete` | 502 | yes | WISeREP answered, but its listing could not be read in full. |
| `busy` | 503 | yes | The service is at capacity for classification. |
| `service_unavailable` | 503 | yes | The service cannot check its request limits, or its storage is down. |
| `source_unavailable` | 503 | yes | WISeREP could not be read. |

A model the API does not offer is refused exactly like a model that does not
exist: `400 invalid_parameter` naming `params.modelType`.

## Retrying

Retry only when `retryable` is `true`, and wait at least `retry_after_seconds`.
A refused request spends none of your allowance. The limits that apply on a
deployment are stated in the OpenAPI document it serves
(`/astrodash/api/v1/openapi.json`); see [Security](security.md).

## Getting help

Write to support@scimma.org with the route, the time of the request and the
`code` you received.
