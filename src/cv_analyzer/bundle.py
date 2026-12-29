"""Versioned inference model bundle schema and integrity-verified loader (Phase 7 -> Phase 8 handoff).

A model bundle is a self-contained directory packaged at the end of Phase 7 and loaded by the
cv-analyzer serving application in Phase 8. It pins:
- bundle_version, framework_version, preprocessing_version, dictionary_version, dataset_version
- Primary inference tier: Branch E, or Tier 3 with its LLM configuration (API keys always come from runtime env vars)
- Fallback chain (branch_e -> tier0, or tier3 -> tier1 -> tier0) and optional Branch E evidence matcher settings
- Calibrator temperatures (T) per tier and two-condition abstention policy (tau + require_valid_span)
- SHA-256 checksums for every packaged artifact file, verified on load.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BUNDLE_SCHEMA_VERSION = "1.0"
BRANCH_E_FOLDER = "artifacts/branch-e"
BRANCH_E_PREFIX = "branch_e/"
REQUIRED_FIELDS = (
    "schema_version",
    "bundle_version",
    "created_at",
    "framework_version",
    "preprocessing_version",
    "dictionary_version",
    "dataset_version",
    "manifest_sha256",
    "primary_tier",
    "fallback_chain",
    "calibration",
    "abstention",
    "artifacts",
)


class BundleError(ValueError):
    """Raised when a model bundle is incomplete, malformed, or fails SHA-256 verification."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class ModelBundle:
    root: Path
    manifest: dict[str, Any]

    @property
    def version(self) -> str:
        return str(self.manifest["bundle_version"])

    @property
    def framework_version(self) -> str:
        return str(self.manifest["framework_version"])

    @property
    def preprocessing_version(self) -> str:
        return str(self.manifest["preprocessing_version"])

    @property
    def dictionary_version(self) -> str:
        return str(self.manifest["dictionary_version"])

    @property
    def fallback_chain(self) -> list[str]:
        return list(self.manifest["fallback_chain"])

    def artifact_path(self, key: str) -> Path:
        entry = self.manifest["artifacts"].get(key)
        if not entry:
            raise BundleError(f"Bundle {self.version} has no artifact {key!r}")
        return self.root / entry["path"]

    def temperature(self, tier: str) -> float:
        entry = (self.manifest.get("calibration") or {}).get(tier)
        if isinstance(entry, dict) and "temperature" in entry:
            return float(entry["temperature"])
        return 1.0

    @property
    def abstention_tau(self) -> float:
        return float(self.manifest["abstention"]["tau"])

    def tau_for(self, tier: str) -> float:
        """The tier's own abstention threshold; the primary model's when the bundle has none for the tier."""
        return float((self.manifest["abstention"].get("tau_by_tier") or {}).get(tier, self.abstention_tau))

    @property
    def branch_e_folder(self) -> Path | None:
        """The folder with the Branch E models, or None for a bundle without them."""
        held = any(key.startswith(BRANCH_E_PREFIX) for key in self.manifest["artifacts"])
        return self.root / BRANCH_E_FOLDER if held else None

    @property
    def require_valid_span(self) -> bool:
        return bool(self.manifest["abstention"].get("require_valid_span", True))


def verify_bundle(bundle_dir: Path | str) -> ModelBundle:
    """Load bundle.json, validate required fields, and check SHA-256 of every packaged artifact."""
    root = Path(bundle_dir)
    manifest_path = root / "bundle.json"
    if not manifest_path.is_file():
        raise BundleError(f"Missing bundle.json in {root}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BundleError(f"Malformed bundle.json: {exc}") from exc

    missing = [k for k in REQUIRED_FIELDS if k not in manifest]
    if missing:
        raise BundleError(f"bundle.json missing required fields: {missing}")
    if manifest["schema_version"] != BUNDLE_SCHEMA_VERSION:
        raise BundleError(f"Unsupported schema_version {manifest['schema_version']!r}")

    # Refuse bundles that accidentally embed secrets.
    raw_text = manifest_path.read_text(encoding="utf-8").lower()
    for forbidden in ("api_key", "secret_key", "sk-or-", "sk-proj-"):
        if forbidden in raw_text:
            raise BundleError(f"Bundle manifest must not contain credential field/token {forbidden!r}")

    artifacts = manifest["artifacts"]
    if not isinstance(artifacts, dict) or "lexicon" not in artifacts or "framework" not in artifacts:
        raise BundleError("Bundle artifacts must include at least 'lexicon' and 'framework'")

    for key, entry in artifacts.items():
        rel = entry.get("path")
        expected = entry.get("sha256")
        if not rel or not expected:
            raise BundleError(f"Artifact {key!r} must specify path and sha256")
        target = (root / rel).resolve()
        if not str(target).startswith(str(root.resolve())):
            raise BundleError(f"Artifact {key!r} path escapes bundle root: {rel}")
        if not target.is_file():
            raise BundleError(f"Artifact {key!r} file is missing: {rel}")
        actual = sha256_file(target)
        if actual != expected:
            raise BundleError(f"Artifact {key!r} hash mismatch: expected {expected[:12]}, got {actual[:12]}")

    tau = float(manifest["abstention"]["tau"])
    taus = [tau, *(manifest["abstention"].get("tau_by_tier") or {}).values()]
    if not all(0.0 <= float(t) <= 1.0 for t in taus):
        raise BundleError(f"Abstention tau must be in [0, 1], got {taus}")

    return ModelBundle(root=root, manifest=manifest)
