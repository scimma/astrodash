# Process Spectrum

Process and classify a single spectrum file or object designation.

## Endpoint

```text
POST /api/v1/process
```

## Description

This is the main endpoint for processing and classifying supernova spectra. It accepts either a file upload or an SN name, processes the spectrum according to specified parameters, and returns both the processed spectrum data and classification results.

## Request

### Content-Type

```text
multipart/form-data
```

### Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `file` | File | No\* | Spectrum file to upload (FITS, DAT, TXT, or LNW) |
| `params` | String (JSON) | No | Processing parameters as JSON string |

\*Either `file` or `objectName` in params is required.

### Processing Parameters

The `params` parameter accepts a JSON string with the following fields:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `modelType` | String | \- | Classifier to use. **Required** unless `model_id` is supplied. Must be one of the active built-in model ids (`dash`, `1dCNN_z`, `1dCNN_noz`, `latent_z`, `latent_noz`); an omitted, unknown, or retired value returns `400`. The valid values track the model registry, so they change as models are added or retired. See [Built-in models](#built-in-models). |
| `objectName` | String | \- | Object designation resolved against WISeREP (e.g., "2002er", "SN2002er", or a survey internal name) |
| `smoothing` | Integer | 0 | Smoothing parameter |
| `knownZ` | Boolean | false | Whether redshift is known. Required (with `zValue`) for `1dCNN_z` and `latent_z`. Not used as a model input for `1dCNN_noz` or `latent_noz`. Optional for `dash`. |
| `zValue` | Float | \- | Redshift value (required if `knownZ` is true, and for models that require redshift as an input) |
| `minWave` | Float | \- | Minimum wavelength in Angstroms |
| `maxWave` | Float | \- | Maximum wavelength in Angstroms |
| `calculateRlap` | Boolean | false | Whether to calculate RLAP values (DASH only) |

### Built-in models

All of the following ids are **public** (listed, ungated). Send them as `params.modelType` the same way as `dash` or `1dCNN_z`.

| `modelType` | Redshift as input | Labels |
|-------------|-------------------|--------|
| `dash` | Optional | DASH type + age-bin templates (for example `Ia-norm` with an `age_bin`) |
| `1dCNN_z` | Required | Five classes: `SN Ia`, `SN Ib/c`, `SN II`, `SN IIn`, `SLSN-I` |
| `1dCNN_noz` | Not an input | Same five classes |
| `latent_z` | Required | Same five classes |
| `latent_noz` | Not an input | Same five classes |

`1dCNN_*` and `latent_*` are not the original DASH type+age template stack. They do not return DASH age bins, twins, or RLAP.

The Transformer model (`transformer`) is retired. It is no longer accepted for new
classifications: sending `modelType=transformer` returns `400` (see
[Common Errors](#common-errors)).

## Response

### Success Response

**Status Code:** `200 OK`

This shape is provisional: it will change to carry the agent response
contract's caveats and provenance.

```json
{
  "spectrum": {
    "x": [3500.0, 3501.0, "..."],
    "y": [0.1, 0.2, "..."],
    "redshift": 0.05
  },
  "classification": {
    "best_matches": [
      {"type": "Ia-norm", "age": "4 to 8", "probability": 0.95, "calibration": "uncalibrated"},
      {"type": "Ia-91T", "age": "2 to 6", "probability": 0.03, "calibration": "uncalibrated"}
    ],
    "best_match": {"type": "Ia", "age": "4 to 8", "probability": 0.98, "calibration": "uncalibrated"},
    "class_probabilities": {"Ia-norm": 0.95, "Ia-91T": 0.03},
    "calibration": "uncalibrated"
  },
  "model_type": "dash",
  "model_id": null
}
```

Every probability is accompanied by `calibration`. No current model has a
calibration measurement, so it reads `uncalibrated`: report the class, and
say that its probability is not calibrated. The API returns no `reliable`
flag.

### Error Responses

Refusals and errors follow the agent response contract; see
[Error Model](../errors.md) for the body and every code.

| Status | Code | When |
|---|---|---|
| 400 | `invalid_parameter` | `modelType` omitted (without `model_id`), unknown or retired, or a `params` value of the wrong type or range |
| 400 | `unsupported_parameter` | A `params` key the route does not accept |
| 400, 422 | `invalid_spectrum` | An unreadable or unsupported file, no file and no `objectName`, or a fetched spectrum that cannot be classified |
| 403 | `not_available` | Classification over the API is switched off on this deployment |
| 404 | `no_eligible_spectrum` | The designation holds no public, classifiable spectrum |
| 405 | `method_not_allowed` | Any method other than POST |
| 409 | `ambiguous_designation` | The designation matches more than one object; `objects` lists them |
| 411 | `length_required` | No `Content-Length` |
| 413 | `payload_too_large` | The body is over the byte cap |
| 429 | `rate_limited` | Over this address's allowance for the minute |
| 500 | `internal_error` | The service failed |
| 502 | `source_incomplete` | WISeREP's listing could not be read in full |
| 503 | `busy`, `service_unavailable`, `source_unavailable` | At capacity, the limiter is unavailable, or WISeREP could not be read |

A `409` body:

```json
{
  "code": "ambiguous_designation",
  "message": "Designation '2002e' matches more than one object (SN 2002ea, SN 2002eb). Choose which one to classify.",
  "retryable": false,
  "param": "params.objectName",
  "objects": [
    {"designation": "SN 2002ea", "object_type": "SN Ia", "redshift": 0.0279},
    {"designation": "SN 2002eb", "object_type": "", "redshift": null}
  ]
}
```

## Examples

### File Upload

#### cURL

```bash
curl -X POST "http://localhost:8000/api/v1/process" \
  -F "file=@spectrum.fits" \
  -F 'params={"modelType": "dash", "smoothing": 6, "knownZ": true, "zValue": 0.5, "calculateRlap": true}'
```

#### Python

```python
import requests

files = {'file': open('spectrum.fits', 'rb')}
data = {
    'params': '{"modelType": "dash", "smoothing": 6, "knownZ": true, "zValue": 0.5}'
}

response = requests.post('http://localhost:8000/api/v1/process',
                        files=files, data=data)
result = response.json()
print(f"Top match: {result['classification']['best_matches'][0]['type']}")
print(f"Probability (uncalibrated): {result['classification']['best_matches'][0]['probability']:.2f}")
```

#### JavaScript

```javascript
const formData = new FormData();
formData.append('file', fileInput.files[0]);
formData.append('params', JSON.stringify({
  modelType: 'dash',
  smoothing: 6,
  knownZ: true,
  zValue: 0.5
}));

fetch('http://localhost:8000/api/v1/process', {
  method: 'POST',
  body: formData
})
.then(response => response.json())
.then(data => console.log(data));
```

### Object Designation

#### cURL

```bash
curl -X POST "http://localhost:8000/api/v1/process" \
  -F 'params={"modelType": "dash", "objectName": "2002er", "smoothing": 4}'
```

#### Python

```python
import requests

data = {
    'params': '{"modelType": "dash", "objectName": "2002er", "smoothing": 4}'
}

response = requests.post('http://localhost:8000/api/v1/process', data=data)
result = response.json()
```

## Processing Details

### Spectrum Processing Pipeline

1. **File Reading**: Supports FITS, DAT, TXT, and LNW formats
2. **Wavelength Range**: Optional filtering by min/max wavelength
3. **Smoothing**: Savitzy-Golay filtering with configurable kernel size
4. **Redshift Correction**: Applies known redshift if provided
5. **Normalization**: Continuum removal and flux normalization
6. **Classification**: ML model prediction with probabilities (uncalibrated)
7. **RLAP Calculation**: Optional relative likelihood analysis

### Classification Results

The classification includes:

- **Top Match**: Highest-probability supernova type
- **Probability**: Score (0-1), with `calibration` beside it
- **All Matches**: Complete list of predictions with scores
- **Age Bins** (`dash` only): Temporal classification within each DASH type
- **RLAP Values** (`dash` only, if `calculateRlap` is true): Relative likelihood ratios

For `1dCNN_z`, `1dCNN_noz`, `latent_z`, and `latent_noz`, `best_matches[].type` is one of `SN Ia`, `SN Ib/c`, `SN II`, `SN IIn`, `SLSN-I`.

## Notes

- **Request size:** at most the deployment's byte cap (4 MB by default), with
  a declared `Content-Length`, and one file per request. See
  [Security](../security.md) for the rate limit and concurrency cap.
- **Retention:** a spectrum you submit is not stored after its answer is
  returned. A spectrum fetched by `objectName` is public data and may be kept.
- **Processing Time**: 1-5 seconds depending on spectrum complexity and model used.
- **Supported Formats**: FITS, DAT, TXT, LNW, CSV, ASCII, FLM, SPEC
