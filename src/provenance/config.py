"""Typed settings over `.env` plus `config/*.yaml`.

Two kinds of configuration live here and they are deliberately separated:

* `Settings` -- environment-scoped knobs (project ids, thresholds, DRY_RUN).
  These change per deployment.
* `RiskPolicy` / `SourceWeights` / `ProtectedTitles` -- governance configuration
  loaded from `config/*.yaml`. These are reviewed artifacts; changing a tier is a
  governance change, not a deployment change, which is why they are files in the
  repository rather than environment variables.

Nothing in this module reads a model. Tier classification, fact resolution
weights and Steward's guardrails are all configuration by construction.
"""

from __future__ import annotations

import functools
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Where `config/` and `web/` live at runtime.
#:
#: From a source checkout this is the repository root, two levels up from
#: `src/provenance/`. Installed as a wheel that arithmetic lands inside
#: site-packages, where there is no `config/` -- so the container sets
#: `PROVENANCE_ROOT=/app` and the governance YAML is found where it was copied.
#: Read from the environment directly rather than from `Settings`, because
#: `Settings` construction must not depend on a path that `Settings` resolves.
REPO_ROOT = Path(os.environ.get("PROVENANCE_ROOT") or Path(__file__).resolve().parents[2])
CONFIG_DIR = REPO_ROOT / "config"


# --------------------------------------------------------------------------- #
# Environment settings
# --------------------------------------------------------------------------- #


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Google Cloud / Vertex
    google_cloud_project: str = ""
    google_cloud_location: str = "global"
    google_genai_use_vertexai: bool = True
    gemini_model: str = "gemini-3.7-flash"
    gemini_model_escalated: str = "gemini-3.1-pro-preview"

    # Firestore
    firestore_database: str = "(default)"
    firestore_emulator_host: str = ""
    store_backend: Literal["firestore", "memory"] = "firestore"

    # Pub/Sub
    pubsub_topic_source_events: str = "provenance-source-events"
    pubsub_topic_proposals: str = "provenance-proposals"

    # Agent thresholds
    resolver_auto_merge_threshold: float = Field(default=0.92, ge=0.0, le=1.0)
    resolver_discard_threshold: float = Field(default=0.45, ge=0.0, le=1.0)
    normalizer_min_confidence: float = Field(default=0.75, ge=0.0, le=1.0)
    normalizer_llm_timeout_seconds: float = Field(default=25.0, gt=0.0)
    """Per-install cap on the Gemini residual call. Without this a single slow
    or stalled Vertex response hangs the whole `/run` request indefinitely --
    there is no retry budget above this, it just fails that one install."""
    normalizer_llm_concurrency: int = Field(default=8, ge=1)
    """How many residual installs may be in flight against Gemini at once.
    Run sequentially, a few hundred unrecognized installs -- each several
    seconds against the model -- turn a single run into many minutes."""
    steward_max_suspensions_per_run: int = Field(default=25, ge=1)
    steward_min_days_idle: int = Field(default=60, ge=0)
    default_grace_hours: int = Field(default=168, ge=1)
    action_plane_min_identity_confidence: float = Field(default=0.70, ge=0.0, le=1.0)

    # Fact resolution
    fact_recency_half_life_days: float = Field(default=30.0, gt=0.0)

    # Safety
    model_armor_enabled: bool = True
    model_armor_template: str = ""
    """Model Armor template id. Empty falls back to the local heuristic
    screener, which keeps the screening path exercisable with no cloud call."""
    model_armor_location: str = "us-central1"
    """Model Armor is regional and has no `global` endpoint, so this is set
    independently of `google_cloud_location` (which must be `global` for the
    Gemini 3.x models)."""
    dry_run: bool = True
    """When true no executor may write to an external system. This is the switch
    that makes the Phase 2 read-only pilot safe; every executor must honour it."""

    # API
    api_key: str = ""

    # ---- Phase 2 connectors --------------------------------------------------
    # Entra ID / Intune share one Microsoft Graph app registration and one
    # client-credentials token (provenance.connectors.graph_auth). Graph's
    # `managedDevices` list has historically needed delegated consent on some
    # tenants even though `DeviceManagementManagedDevices.Read.All` is an
    # application-permission scope; the connector surfaces that as an auth
    # error rather than silently returning nothing, so it is diagnosable
    # against a specific tenant rather than assumed here.
    entra_tenant_id: str = ""
    entra_client_id: str = ""
    entra_client_secret: str = ""

    jamf_base_url: str = ""
    jamf_client_id: str = ""
    jamf_client_secret: str = ""
    """Jamf Pro API OAuth2 client-credentials. Basic Auth on the Classic API
    was disabled as of Jamf Pro 11.5.0; this is the only supported path."""

    sccm_connection_string: str = ""
    """ODBC connection string for the site database. SCCM is the one source
    that is a SQL view, not a REST API -- `connectors/sccm.py` needs `pyodbc`
    (the `connectors` extra), which is not installed by default."""

    okta_domain: str = ""
    okta_api_token: str = ""

    servicenow_instance_url: str = ""
    servicenow_username: str = ""
    servicenow_password: str = ""
    servicenow_client_id: str = ""
    servicenow_client_secret: str = ""
    """OAuth2 client-credentials is tried first when both are set; Basic Auth
    is the fallback. A Personal Developer Instance issues both by default."""

    @field_validator("resolver_discard_threshold")
    @classmethod
    def _discard_below_auto_merge(cls, v: float, info: ValidationInfo) -> float:
        ceiling = info.data.get("resolver_auto_merge_threshold")
        if ceiling is not None and v >= ceiling:
            raise ValueError(
                "resolver_discard_threshold must be below resolver_auto_merge_threshold; "
                "otherwise there is no residual band for the model to see"
            )
        return v


@functools.lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


# --------------------------------------------------------------------------- #
# Governance configuration (config/*.yaml)
# --------------------------------------------------------------------------- #


class UnknownActionKindError(KeyError):
    """Raised when a proposal names an action kind absent from the tier table.

    An action with no tier has no governance, so it is refused rather than
    defaulted -- defaulting an unknown action to T0 would be the single easiest
    way to smuggle an ungoverned write into the system.
    """

    def __init__(self, action_kind: str) -> None:
        super().__init__(action_kind)
        self.action_kind = action_kind

    def __str__(self) -> str:
        return f"action_kind {self.action_kind!r} is not present in config/risk_policy.yaml"


class ActionPolicy(BaseModel):
    """One row of the tier table."""

    tier: int = Field(ge=0, le=3)
    grace_hours: int | None = None
    hard_block: bool = False

    @field_validator("grace_hours")
    @classmethod
    def _grace_only_on_t1(cls, v: int | None, info: ValidationInfo) -> int | None:
        if v is not None and info.data.get("tier") != 1:
            raise ValueError("grace_hours is meaningful only on tier 1 actions")
        return v


class EscalationRule(BaseModel):
    name: str
    condition: str
    effect: Literal["escalate_one_tier"]


class RiskPolicy(BaseModel):
    """The deterministic tier table. Loaded once, never model-derived."""

    actions: dict[str, ActionPolicy]
    escalation_rules: list[EscalationRule] = []
    floors: dict[str, float] = {}

    def known_action(self, action_kind: str) -> bool:
        return action_kind in self.actions

    def base_tier(self, action_kind: str) -> int:
        try:
            return self.actions[action_kind].tier
        except KeyError as exc:
            raise UnknownActionKindError(action_kind) from exc

    def is_hard_blocked(self, action_kind: str) -> bool:
        policy = self.actions.get(action_kind)
        return bool(policy and policy.hard_block)

    def grace_hours(self, action_kind: str, default: int) -> int:
        policy = self.actions.get(action_kind)
        if policy is None or policy.grace_hours is None:
            return default
        return policy.grace_hours

    @property
    def action_plane_min_identity_confidence(self) -> float:
        return self.floors.get("action_plane_min_identity_confidence", 0.70)


class RecencyConfig(BaseModel):
    half_life_days: float = Field(default=30.0, gt=0.0)
    by_subject_type: dict[str, float] = {}


class SourceWeights(BaseModel):
    weights: dict[str, float]
    default_weight: float = Field(default=0.5, ge=0.0, le=1.0)
    recency: RecencyConfig = RecencyConfig()

    def weight_for(self, source: str) -> float:
        return self.weights.get(str(source), self.default_weight)

    def half_life_for(self, subject_type: str | None = None) -> float:
        if subject_type is not None:
            override = self.recency.by_subject_type.get(str(subject_type))
            if override is not None:
                return override
        return self.recency.half_life_days


class ProtectedTitles(BaseModel):
    protected_title_ids: list[str] = []
    protected_title_markers: list[str] = []
    protected_employment_statuses: list[str] = []
    min_days_since_assignment_when_signal_less: int = 90

    def is_protected(self, title_id: str, product: str | None = None) -> bool:
        if title_id in self.protected_title_ids:
            return True
        if product:
            lowered = product.lower()
            return any(marker.lower() in lowered for marker in self.protected_title_markers)
        return False


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@functools.lru_cache(maxsize=1)
def get_risk_policy(path: str | None = None) -> RiskPolicy:
    source = Path(path) if path else CONFIG_DIR / "risk_policy.yaml"
    return RiskPolicy.model_validate(_load_yaml(source))


@functools.lru_cache(maxsize=1)
def get_source_weights(path: str | None = None) -> SourceWeights:
    source = Path(path) if path else CONFIG_DIR / "source_weights.yaml"
    return SourceWeights.model_validate(_load_yaml(source))


@functools.lru_cache(maxsize=1)
def get_protected_titles(path: str | None = None) -> ProtectedTitles:
    source = Path(path) if path else CONFIG_DIR / "protected_titles.yaml"
    return ProtectedTitles.model_validate(_load_yaml(source))


def reset_config_cache() -> None:
    """Drop every cached loader. Tests use this; production never calls it."""
    get_settings.cache_clear()
    get_risk_policy.cache_clear()
    get_source_weights.cache_clear()
    get_protected_titles.cache_clear()
