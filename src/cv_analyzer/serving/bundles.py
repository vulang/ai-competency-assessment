"""Model bundles from the private MinIO bucket, cached on local disk and in memory.

A bundle holds a pickled model, so loading one can run code. The caller therefore names the bundle by
version and by the SHA-256 of its bundle.json as recorded in the model registry: the hash pins the
manifest, and the manifest pins every artifact. A bundle changed in the bucket after registration is
refused.

Settings: CV_MODELS_ENDPOINT (host:port), CV_MODELS_ACCESS_KEY, CV_MODELS_SECRET_KEY, CV_MODELS_SECURE,
CV_MODELS_BUCKET (cv-models) and CV_BUNDLE_CACHE. The bucket holds one folder per version.
"""
import json
import logging
import os
import re
import shutil
import tempfile
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import joblib

from ..annotation.framework import from_seed
from ..bundle import BundleError, ModelBundle, sha256_file, verify_bundle
from ..research import tier0

if TYPE_CHECKING:
    from .evidence import EvidenceModel

logger = logging.getLogger("cv_analyzer")
VERSION = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
MANIFEST = "bundle.json"
# With the Branch E models, one bundle takes several gigabytes of memory.
MAX_LOADED = 1


class BundleUnavailable(Exception):
    """The bundle cannot be used; `code` is safe to return and log."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class LoadedBundle:
    bundle: ModelBundle
    sha256: str
    framework: dict
    lexicon: tier0.Lexicon
    tier1: dict | None
    branch_e: "EvidenceModel | None" = None


_loaded: OrderedDict[tuple[str, str], LoadedBundle] = OrderedDict()
_lock = threading.Lock()


def bucket() -> str:
    return os.environ.get("CV_MODELS_BUCKET") or "cv-models"


def client():
    """A MinIO client, or None when no endpoint is configured."""
    endpoint = os.environ.get("CV_MODELS_ENDPOINT")
    if not endpoint:
        return None
    from minio import Minio
    return Minio(endpoint, access_key=os.environ.get("CV_MODELS_ACCESS_KEY"),
                 secret_key=os.environ.get("CV_MODELS_SECRET_KEY"),
                 secure=os.environ.get("CV_MODELS_SECURE", "false").lower() == "true")


def cache_dir() -> Path:
    return Path(os.environ.get("CV_BUNDLE_CACHE") or Path(tempfile.gettempdir()) / "cv-bundles")


def loaded_versions() -> list[str]:
    return [version for version, _ in _loaded]


def _download(version: str, sha256: str, target: Path) -> None:
    store = client()
    if store is None:
        raise BundleUnavailable("bundle_store_not_configured")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=target.parent))
    try:
        store.fget_object(bucket(), f"{version}/{MANIFEST}", str(staging / MANIFEST))
        if sha256_file(staging / MANIFEST) != sha256:
            raise BundleUnavailable("bundle_hash_mismatch")
        manifest = json.loads((staging / MANIFEST).read_text(encoding="utf-8"))
        for entry in manifest["artifacts"].values():
            destination = (staging / entry["path"]).resolve()
            if not destination.is_relative_to(staging.resolve()):
                raise BundleUnavailable("bundle_invalid")
            store.fget_object(bucket(), f"{version}/{entry['path']}", str(destination))
        shutil.rmtree(target, ignore_errors=True)
        staging.rename(target)
    except BundleUnavailable:
        raise
    except Exception as exc:
        raise BundleUnavailable("bundle_download_failed") from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _load(root: Path, version: str, sha256: str) -> LoadedBundle:
    if sha256_file(root / MANIFEST) != sha256:
        raise BundleUnavailable("bundle_hash_mismatch")
    try:
        bundle = verify_bundle(root)
        if bundle.version != version:
            raise BundleUnavailable("bundle_invalid")
        framework = from_seed(bundle.artifact_path("framework"))
        lexicon = tier0.Lexicon.load(bundle.artifact_path("lexicon"))
    except (BundleError, ValueError, KeyError, OSError) as exc:
        raise BundleUnavailable("bundle_invalid") from exc
    try:
        tier1 = joblib.load(bundle.artifact_path("tier1_model"))
    except Exception:  # e.g. another scikit-learn version; inference then falls back to Tier 0
        tier1 = None
    return LoadedBundle(bundle, sha256, framework, lexicon, tier1, _load_branch_e(bundle, framework, lexicon))


def _load_branch_e(bundle: ModelBundle, framework: dict, lexicon: tier0.Lexicon) -> "EvidenceModel | None":
    if bundle.branch_e_folder is None:
        return None
    try:
        from .evidence import EvidenceModel
        return EvidenceModel.load(bundle.branch_e_folder, framework, lexicon)
    except Exception as exc:  # e.g. PyTorch is not installed; evidence then comes from the Tier 0 rules
        logger.error("Branch E of %s cannot be loaded: %s", bundle.version, type(exc).__name__)
        return None


def get_bundle(version: str, sha256: str) -> LoadedBundle:
    """The verified bundle, downloaded and loaded once per version and hash."""
    if not VERSION.fullmatch(version):
        raise BundleUnavailable("bundle_invalid")
    key = (version, sha256)
    with _lock:
        if key in _loaded:
            _loaded.move_to_end(key)
            return _loaded[key]
        root = cache_dir() / f"{version}-{sha256[:16]}"
        if not (root / MANIFEST).is_file():
            _download(version, sha256, root)
        while len(_loaded) >= MAX_LOADED:
            _loaded.popitem(last=False)
        _loaded[key] = _load(root, version, sha256)
        return _loaded[key]
