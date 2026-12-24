"""Upload a packaged bundle to the model bucket, so that an administrator can register and activate it.

A published version is immutable: uploading different content under the same version is refused.
bundle.json goes last, so an interrupted upload is never listed as a version.

Usage: CV_MODELS_ENDPOINT=localhost:9000 CV_MODELS_ACCESS_KEY=... CV_MODELS_SECRET_KEY=... \\
           python -m cv_analyzer.serving.publish data/cv-private/bundles/<version>
"""
import argparse
import hashlib
from pathlib import Path

from ..bundle import sha256_file, verify_bundle
from . import bundles


def publish(root: Path, store, bucket: str) -> str:
    """Upload the verified bundle and return the SHA-256 of its manifest."""
    from minio.error import S3Error
    bundle = verify_bundle(root)
    if not bundles.VERSION.fullmatch(bundle.version):
        raise ValueError(f"Invalid bundle version {bundle.version!r}")
    digest = sha256_file(root / bundles.MANIFEST)
    if not store.bucket_exists(bucket):
        store.make_bucket(bucket)
    manifest_key = f"{bundle.version}/{bundles.MANIFEST}"
    try:
        response = store.get_object(bucket, manifest_key)
        try:
            existing = hashlib.sha256(response.read()).hexdigest()
        finally:
            response.close()
            response.release_conn()
        if existing != digest:
            raise ValueError(f"{bundle.version} is already published with different content")
        return digest
    except S3Error as exc:
        if exc.code != "NoSuchKey":
            raise
    for entry in bundle.manifest["artifacts"].values():
        store.fput_object(bucket, f"{bundle.version}/{entry['path']}", str(root / entry["path"]))
    store.fput_object(bucket, manifest_key, str(root / bundles.MANIFEST), content_type="application/json")
    return digest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    store = bundles.client()
    if store is None:
        parser.error("set CV_MODELS_ENDPOINT, CV_MODELS_ACCESS_KEY and CV_MODELS_SECRET_KEY")
    print(f"Published {args.bundle.name} to {bundles.bucket()}: bundle.json SHA-256 {publish(args.bundle, store, bundles.bucket())}")


if __name__ == "__main__":
    main()
