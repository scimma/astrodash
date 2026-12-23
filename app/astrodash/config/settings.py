from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic_settings.sources import DotEnvSettingsSource, EnvSettingsSource
from pydantic import AliasChoices, Field, AnyUrl, field_validator, model_validator
from typing import Any, Optional, List, Dict
import os


# Field groups shared by the raw-string sources below and the mode="before"
# validators further down, so the two lists cannot drift apart.
_HOST_LIST_FIELDS = ("allowed_hosts", "cors_origins")
_LABEL_MAPPING_FIELDS = ("label_mapping", "website_final_label_mapping")
_RAW_STRING_FIELDS = frozenset(_HOST_LIST_FIELDS + _LABEL_MAPPING_FIELDS)


class _RawStringDecodeMixin:
    """Let the string-parsing fields see their raw configured value.

    pydantic-settings JSON-decodes every complex-typed field before any
    validator runs, so ``ASTRODASH_ALLOWED_HOSTS="a.example,b.example"``
    raises ``SettingsError`` instead of reaching ``split_str``. The fields in
    ``_RAW_STRING_FIELDS`` each carry a ``mode="before"`` validator that
    already accepts the string form, so decode as JSON where that succeeds and
    hand the raw string over where it does not. Both spellings keep working:
    ``["a.example"]`` and ``a.example,b.example``.

    Mixed into both sources on purpose. Wrapping only the process-environment
    source would leave the same value failing when it came from an env file.
    """

    def decode_complex_value(self, field_name, field, value):
        if field_name in _RAW_STRING_FIELDS:
            try:
                return super().decode_complex_value(field_name, field, value)
            except ValueError:
                return value
        return super().decode_complex_value(field_name, field, value)


class _AstrodashEnvSettingsSource(_RawStringDecodeMixin, EnvSettingsSource):
    pass


class _AstrodashDotEnvSettingsSource(_RawStringDecodeMixin, DotEnvSettingsSource):
    pass


class Settings(BaseSettings):
    # General
    app_name: str = Field("AstroDash API")
    environment: str = Field("production")
    debug: bool = Field(False)

    # API
    api_prefix: str = Field("/api/v1")
    allowed_hosts: List[str] = Field(["*"])  # Allow all hosts for API usage
    cors_origins: List[str] = Field(["*"])    # Allow all origins for API usage

    # Security Settings
    secret_key: str = Field("your-super-secret-key-here-make-it-very-long-and-secure-32-chars-min")
    access_token_expire_minutes: int = Field(60 * 24)

    # Rate Limiting
    rate_limit_requests_per_minute: int = Field(600)
    rate_limit_burst_limit: int = Field(100)

    # Security Headers
    enable_hsts: bool = Field(True)
    enable_csp: bool = Field(True)
    enable_permissions_policy: bool = Field(True)

    # Input Validation
    max_request_size: int = Field(100 * 1024 * 1024)  # 100MB
    max_file_size: int = Field(50 * 1024 * 1024)  # 50MB

    # Session Security
    session_cookie_secure: bool = Field(True)
    session_cookie_httponly: bool = Field(True)
    session_cookie_samesite: str = Field("strict")

    # Database
    db_url: Optional[AnyUrl] = Field(
        None,
        validation_alias=AliasChoices("ASTRODASH_DATABASE_URL"),
    )
    db_echo: bool = Field(False)

    # S3 Object Storage
    s3_endpoint_url: str = Field("")
    s3_access_key_id: str = Field("")
    s3_secret_access_key: str = Field("")
    s3_region_name: str = Field("")
    s3_bucket: str = Field("")

    # Data Storage (External to application code)
    data_dir: str = Field("/mnt/astrodash-data")
    storage_dir: str = Field("/mnt/astrodash-data")

    # ML Model Paths (External data directory)
    user_model_dir: str = Field("/mnt/astrodash-data/user_models")
    dash_model_path: str = Field("/mnt/astrodash-data/pre_trained_models/dash/zeroZ/pytorch_model.pth")
    dash_training_params_path: str = Field("/mnt/astrodash-data/pre_trained_models/dash/zeroZ/training_params.pickle")
    transformer_model_path: str = Field("/mnt/astrodash-data/pre_trained_models/transformer/TF_wiserep_v6.pt")

    # website_final 1D CNN / latent (External data directory)
    # Layout under data_dir mirrors the dash/transformer entries above; the
    # artifacts ship in the S3 data manifest (docs/admin/updating-data-files.md).
    oned_cnn_z_model_path: str = Field(
        "/mnt/astrodash-data/pre_trained_models/1dcnn/z/model.pth",
        validation_alias=AliasChoices("ASTRODASH_1DCNN_Z_MODEL_PATH"),
    )
    oned_cnn_z_class_mapping_path: str = Field(
        "/mnt/astrodash-data/pre_trained_models/1dcnn/z/class_mapping.json",
        validation_alias=AliasChoices("ASTRODASH_1DCNN_Z_CLASS_MAPPING_PATH"),
    )
    oned_cnn_noz_model_path: str = Field(
        "/mnt/astrodash-data/pre_trained_models/1dcnn/noz/model.pth",
        validation_alias=AliasChoices("ASTRODASH_1DCNN_NOZ_MODEL_PATH"),
    )
    oned_cnn_noz_class_mapping_path: str = Field(
        "/mnt/astrodash-data/pre_trained_models/1dcnn/noz/class_mapping.json",
        validation_alias=AliasChoices("ASTRODASH_1DCNN_NOZ_CLASS_MAPPING_PATH"),
    )
    latent_z_encoder_path: str = Field("/mnt/astrodash-data/pre_trained_models/latent/z/encoder.pt")
    latent_z_classifier_path: str = Field("/mnt/astrodash-data/pre_trained_models/latent/z/classifier.pt")
    latent_noz_encoder_path: str = Field("/mnt/astrodash-data/pre_trained_models/latent/noz/encoder.pt")
    latent_noz_classifier_path: str = Field("/mnt/astrodash-data/pre_trained_models/latent/noz/classifier.pt")

    # DAEP spectral twins explorer: the browser-facing bundle, served publicly
    # (see infrastructure/explorer/daep_bundle.py and astrodash/middleware.py).
    daep_twins_bundle_dir: str = Field("/mnt/astrodash-data/explorer/daep")
    # The explorer's other datasets, each a bundle laid out like daep/, and the
    # literature-phase catalog shared by all of them.
    daep_twins_observer_frame_dir: str = Field(
        "/mnt/astrodash-data/explorer/daep_observer_frame"
    )
    daep_twins_multi_object_dir: str = Field(
        "/mnt/astrodash-data/explorer/daep_multi_object"
    )
    daep_twins_literature_dir: str = Field(
        "/mnt/astrodash-data/explorer/daep_literature"
    )
    # Uploaded-spectrum twins search. The rest-frame encoder is the published
    # latent encoder its bundle was built from.
    daep_twins_encoder_path: str = Field(
        "/mnt/astrodash-data/pre_trained_models/latent/z/encoder.pt"
    )
    daep_twins_server_dir: str = Field("/mnt/astrodash-data/explorer/daep_server")
    daep_twins_observer_frame_encoder_path: str = Field(
        "/mnt/astrodash-data/pre_trained_models/daep_twins/observer_frame/encoder.pt"
    )
    daep_twins_observer_frame_server_dir: str = Field(
        "/mnt/astrodash-data/explorer/daep_observer_frame_server"
    )
    daep_twins_multi_object_encoder_path: str = Field(
        "/mnt/astrodash-data/pre_trained_models/daep_twins/multi_object_rest/encoder.pt"
    )
    daep_twins_multi_object_server_dir: str = Field(
        "/mnt/astrodash-data/explorer/daep_multi_object_server"
    )
    # Parsing an uploaded spectrum briefly takes about nine times its text
    # size in memory, so the byte limits bound each upload's peak memory as
    # well as its work. Measured with three workers holding every model in a
    # 1 CPU, 2560Mi container: two uploads at these limits running at once
    # peaked at 2.1 GiB and finished in 25 s. A typical spectrum is ~50 KB,
    # so 250 of them fit well inside the 32 MB budget.
    twins_upload_max_request_bytes: int = Field(32 * 1024 * 1024)
    twins_upload_max_files: int = Field(30)
    twins_upload_max_file_bytes: int = Field(16 * 1024 * 1024)
    twins_upload_max_zip_members: int = Field(250)
    twins_upload_max_decompressed_bytes: int = Field(32 * 1024 * 1024)
    twins_upload_max_spectra: int = Field(250)
    # The chart sets this to one fewer than the gunicorn worker count, so a
    # worker stays free for pages.
    twins_upload_max_concurrent: int = Field(1)
    twins_upload_lock_seconds: int = Field(330)

    # REST API classification and redshift estimation. Closed unless switched
    # on per deployment, and treated as closed while SECRET_KEY is the
    # committed placeholder, because the rate limiter keys its hash from it.
    api_classification_enabled: bool = Field(False)
    # Requests a minute from one address, classify and redshift together.
    api_rate_limit_per_minute: int = Field(20)
    # API classifications running at once. Each also takes one of the
    # site-wide slots the twins upload gate uses.
    api_max_concurrent: int = Field(1)
    # Largest request body an API classification reads, in bytes.
    api_upload_max_bytes: int = Field(4 * 1024 * 1024)
    # Most data a FITS spectrum may declare once decoded, checked before any
    # of it is read: a small tile-compressed file can expand to gigabytes.
    spectrum_file_max_decoded_bytes: int = Field(16 * 1024 * 1024)
    # Seconds a caller refused as busy is told to wait.
    api_busy_retry_after_seconds: int = Field(30)
    # How long a classification's slots are held at most: just past the
    # gunicorn timeout, so a killed worker's slots expire on their own.
    api_slot_lease_seconds: int = Field(330)

    # The classify page keeps the uploaded file and its processed arrays so a
    # researcher can re-run with other settings without uploading again. That
    # copy lives only in the Django ``upload_copies`` cache (its location is
    # ASTRODASH_UPLOAD_COPY_CACHE_DIR, read by the Django settings), for this
    # long, and only for a file of at most this many bytes.
    upload_copy_ttl_seconds: int = Field(3600)
    upload_copy_max_bytes: int = Field(2 * 1024 * 1024)

    # Template and Line List Paths (External data directory)
    # Resolved in model_validator when default path is missing (e.g. dev without /mnt/astrodash-data)
    template_path: str = Field("/mnt/astrodash-data/pre_trained_models/templates/sn_and_host_templates.npz")
    line_list_path: str = Field("/mnt/astrodash-data/pre_trained_models/templates/sneLineList.txt")

    # ML Configuration Parameters
    # DASH model parameters
    nw: int = Field(1024)  # Number of wavelength bins
    w0: float = Field(3500.0)  # Minimum wavelength in Angstroms
    w1: float = Field(10000.0)  # Maximum wavelength in Angstroms

    # Transformer model parameters
    label_mapping: Dict[str, int] = Field({'Ia': 0, 'IIn': 1, 'SLSNe-I': 2, 'II': 3, 'Ib/c': 4})

    # Transformer architecture parameters
    transformer_bottleneck_length: int = Field(1)
    transformer_model_dim: int = Field(128)
    transformer_num_heads: int = Field(4)
    transformer_num_layers: int = Field(6)
    transformer_ff_dim: int = Field(256)
    transformer_dropout: float = Field(0.1)
    transformer_selfattn: bool = Field(False)

    # 1D CNN / latent — architecture frozen with the checkpoints
    website_final_label_mapping: Dict[str, int] = Field({"SN Ia": 0, "SN Ib/c": 1, "SN II": 2, "SN IIn": 3, "SLSN-I": 4})
    latent_encoder_n_wave: int = Field(1320)
    latent_encoder_lam_min: float = Field(3200.0)
    latent_encoder_lam_max: float = Field(9800.0)
    latent_encoder_dlam: float = Field(5.0)
    latent_encoder_min_finite_bins: int = Field(50)
    latent_encoder_flux_clip: float = Field(50.0)
    latent_encoder_bottleneck_length: int = Field(16)
    latent_encoder_bottleneck_dim: int = Field(64)
    latent_encoder_model_dim: int = Field(128)
    latent_encoder_num_heads: int = Field(4)
    latent_encoder_num_layers: int = Field(4)
    latent_encoder_ff_dim: int = Field(256)
    latent_encoder_dropout: float = Field(0.15)
    latent_encoder_selfattn: bool = Field(False)
    latent_encoder_concat: bool = Field(True)
    latent_encoder_cross_attn_only: bool = Field(False)
    latent_encoder_hidden_len: int = Field(256)
    latent_mlp_head_hidden: int = Field(256)
    latent_mlp_head_dropout: float = Field(0.25)

    def oned_cnn_input_length(self) -> int:
        return self.nw + 1

    def website_final_idx_to_label(self) -> Dict[int, str]:
        return {idx: name for name, idx in self.website_final_label_mapping.items()}

    def latent_encoder_latent_flat(self) -> int:
        return self.latent_encoder_bottleneck_length * self.latent_encoder_bottleneck_dim

    def latent_encoder_ctor_kwargs(self) -> Dict[str, Any]:
        return {
            "bottleneck_length": self.latent_encoder_bottleneck_length,
            "bottleneck_dim": self.latent_encoder_bottleneck_dim,
            "model_dim": self.latent_encoder_model_dim,
            "num_heads": self.latent_encoder_num_heads,
            "num_layers": self.latent_encoder_num_layers,
            "ff_dim": self.latent_encoder_ff_dim,
            "dropout": self.latent_encoder_dropout,
            "selfattn": self.latent_encoder_selfattn,
            "concat": self.latent_encoder_concat,
            "cross_attn_only": self.latent_encoder_cross_attn_only,
            "hidden_len": self.latent_encoder_hidden_len,
        }

    def latent_encoder_wavelength_grid(self) -> List[float]:
        nbins = int(
            (self.latent_encoder_lam_max - self.latent_encoder_lam_min)
            / self.latent_encoder_dlam
        )
        edges = [
            self.latent_encoder_lam_min + self.latent_encoder_dlam * i
            for i in range(nbins + 1)
        ]
        return [0.5 * (edges[i] + edges[i + 1]) for i in range(nbins)]

    # User model parameters
    user_model_reliability_threshold: float = Field(0.5)

    # WISeREP transport
    # Bounds on the by-name lookup's outbound requests. The export is capped
    # at 50 rows per page and takes a measured 5.4 to 10.2 seconds per page,
    # against a 300-second deployment limit across two workers; the deadline
    # and page cap below keep a slow upstream from holding a worker past it.
    # The request interval matches the spacing the offline scraper applies.
    wiserep_base_url: str = "https://www.wiserep.org"
    wiserep_connect_timeout: float = 5.0
    wiserep_read_timeout: float = 30.0
    wiserep_total_deadline_seconds: float = 120.0
    wiserep_page_cap: int = 10
    wiserep_min_request_interval_seconds: float = 1.0
    wiserep_download_deadline_seconds: float = 60.0

    # WISeREP resolution reuse
    # A stored candidate set is served without asking WISeREP again until it
    # ages past wiserep_candidate_set_ttl_seconds, after which the next lookup
    # of that designation re-resolves it so an epoch WISeREP published later is
    # offered. That narrows R13 from "a repeat lookup makes no outbound
    # request" to "a repeat lookup makes no outbound download": the
    # re-resolution is one search, and the already retained spectrum still
    # comes from local storage.
    # A refusal is cached for wiserep_refusal_cache_ttl_seconds so a designation
    # that refuses does not re-paginate the export on every submission; it is
    # kept short because the conditions behind a refusal (an embargo lifting, a
    # partial export completing) can change at any time.
    # wiserep_resolution_wait_seconds bounds how long a second caller for the
    # same designation waits on the first caller's resolution before resolving
    # it itself.
    wiserep_candidate_set_ttl_seconds: float = 86400.0
    wiserep_refusal_cache_ttl_seconds: float = 120.0
    wiserep_resolution_wait_seconds: float = 150.0

    # Usage recording (astrodash.core.usage)
    # Recording is on only when the URL, database, username, password and
    # environment tag are all set; see astrodash.core.usage.config. The
    # credentials are plain optional strings so that no validator can fail and
    # echo a value in its error. The certificate and key are optional, but must
    # be configured together. Each write is bounded by the connect and read
    # limits and is never retried; a failed write skips writes for the pause
    # length. New visitor IDs are capped per worker process per hour.
    # Retention days describes, and does not set, how long InfluxDB keeps
    # events: the retention policy on the database deletes them. The privacy
    # notice states this number, and startup warns when the policy differs.
    usage_influx_url: Optional[str] = None
    usage_influx_database: Optional[str] = None
    usage_influx_username: Optional[str] = None
    usage_influx_password: Optional[str] = None
    usage_influx_retention_policy: Optional[str] = None
    usage_influx_cert_path: Optional[str] = None
    usage_influx_key_path: Optional[str] = None
    usage_environment: Optional[str] = None
    usage_connect_timeout: float = 2.0
    usage_read_timeout: float = 3.0
    usage_pause_seconds: float = 60.0
    usage_visitor_id_cap_per_hour: int = 20
    usage_retention_days: int = Field(90, ge=1)
    # DB-IP Lite country and ASN databases, which turn a consenting visitor's
    # address into a country and a network owner.
    usage_country_db_path: str = "/mnt/astrodash-data/geoip/dbip-country-lite.mmdb"
    usage_asn_db_path: str = "/mnt/astrodash-data/geoip/dbip-asn-lite.mmdb"

    # Logging
    log_dir: str = Field("logs")
    log_level: str = Field("INFO")

    # env_prefix is what makes the documented ASTRODASH_* names bind. Without
    # it pydantic-settings looks up the bare field name, so every ASTRODASH_*
    # variable is read as unset. case_sensitive must stay False so the
    # upper-case variable reaches the lower-case field. Five fields whose
    # documented name the prefix cannot produce carry a validation_alias.
    model_config = SettingsConfigDict(
        env_prefix="ASTRODASH_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        # The five aliased fields below are otherwise unsettable by keyword:
        # Settings(db_url=...) would silently land in model_extra.
        populate_by_name=True,
        # An empty ASTRODASH_* value means "unset", not "blank this default".
        # env/.env.default already uses blank placeholders (ASTRODASH_S3_REGION_NAME =).
        env_ignore_empty=True,
        extra="allow",  # Allow extra fields from environment
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        """Swap in the env source that preserves raw strings."""
        return (
            init_settings,
            _AstrodashEnvSettingsSource(settings_cls),
            _AstrodashDotEnvSettingsSource(settings_cls),
            file_secret_settings,
        )

    @field_validator(*_HOST_LIST_FIELDS, mode="before")
    @classmethod
    def split_str(cls, v):
        if isinstance(v, str):
            return [i.strip() for i in v.split(",") if i.strip()]
        return v

    @field_validator(*_LABEL_MAPPING_FIELDS, mode="before")
    @classmethod
    def parse_label_mapping(cls, v):
        if isinstance(v, str):
            import json
            try:
                return json.loads(v)
            except json.JSONDecodeError:
                return v
        return v

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key(cls, v):
        if v == "supersecret" and os.getenv("ENVIRONMENT") == "production":
            raise ValueError("SECRET_KEY must be set to a secure value in production")
        if len(v) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters long")
        return v

    @field_validator("environment")
    @classmethod
    def validate_environment(cls, v):
        allowed_environments = ["development", "staging", "production", "test"]
        if v not in allowed_environments:
            raise ValueError(f"Environment must be one of: {allowed_environments}")
        return v

    @field_validator("session_cookie_samesite")
    @classmethod
    def validate_session_cookie_samesite(cls, v):
        allowed_values = ["strict", "lax", "none"]
        if v not in allowed_values:
            raise ValueError(f"SESSION_COOKIE_SAMESITE must be one of: {allowed_values}")
        return v

    @model_validator(mode="after")
    def resolve_data_paths_when_missing(self):
        """When line_list_path or template_path does not exist, use the same relative path
        under data_dir (pre_trained_models/templates/). Set ASTRODASH_DATA_DIR so the file
        is found there."""
        templates_subdir = os.path.join("pre_trained_models", "templates")
        if not os.path.exists(self.line_list_path):
            candidate = os.path.join(self.data_dir, templates_subdir, "sneLineList.txt")
            if os.path.exists(candidate):
                object.__setattr__(self, "line_list_path", candidate)
        if not os.path.exists(self.template_path):
            candidate = os.path.join(self.data_dir, templates_subdir, "sn_and_host_templates.npz")
            if os.path.exists(candidate):
                object.__setattr__(self, "template_path", candidate)
        return self


def get_settings() -> Settings:
    return Settings()
