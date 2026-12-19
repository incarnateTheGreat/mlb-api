"""Optional personal-machine embedding adapter. Importing this file loads no model."""

import argparse
import hashlib
import importlib
import json
import os
import re
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from unittest.mock import patch

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MANIFEST = "mlb_embedding_manifest.json"
MODEL_FILES = (
    "1_Pooling/config.json", "config.json", "config_sentence_transformers.json",
    "modules.json", "model.safetensors", "sentence_bert_config.json",
    "special_tokens_map.json", "tokenizer.json", "tokenizer_config.json", "vocab.txt",
    "README.md",
)
OPTIONAL_FILES = ("LICENSE", "LICENSE.txt")


def validate_revision(revision: str) -> None:
    if re.fullmatch(r"[0-9a-f]{40}", revision) is None:
        raise ValueError("Use a full lowercase 40-character model commit SHA")


def file_hash(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


@contextmanager
def model_environment(*, offline: bool):
    """Set library controls before lazy imports; do not alter TLS verification."""
    settings = {
        "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
        "DO_NOT_TRACK": "1", "TOKENIZERS_PARALLELISM": "false",
    }
    if offline:
        settings.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    with patch.dict(os.environ, settings):
        yield


def download_model(destination: Path, revision: str, *, approved: bool = False) -> dict:
    """Explicit network operation, ONLY on the user's approved personal machine."""
    if not approved:
        raise PermissionError("Personal-machine approval required")
    validate_revision(revision)
    if destination.exists():
        raise FileExistsError("Use a new model directory")
    with model_environment(offline=False):
        hub = importlib.import_module("huggingface_hub")
        info = hub.model_info(MODEL_ID, revision=revision, token=False)
        # Do not silently download a branch, a gated model, or a different license.
        if info.sha != revision or info.card_data is None or info.card_data.get("license") != "apache-2.0":
            raise ValueError("Revision/license metadata must be reviewed")
        available = {item.rfilename for item in info.siblings}
        if not set(MODEL_FILES).issubset(available):
            raise ValueError("Required safetensors/tokenizer files missing")
        selected = list(MODEL_FILES) + [name for name in OPTIONAL_FILES if name in available]
        destination.mkdir(parents=True, exist_ok=False)
        hub.snapshot_download(
            repo_id=MODEL_ID, revision=revision, local_dir=str(destination),
            allow_patterns=selected, token=False, max_workers=2,
        )
    manifest = {
        "schema_version": 1, "model_id": MODEL_ID, "revision": revision,
        "license_metadata": "apache-2.0",
        "files": {name: file_hash(destination / name) for name in selected},
    }
    with (destination / MANIFEST).open("x", encoding="utf-8") as output:
        json.dump(manifest, output, indent=2)
        output.write("\n")
    return verify_model(destination)


def verify_model(directory: Path) -> dict:
    """Detect missing/changed snapshot files before importing model libraries.

    Local hashes detect accidental changes, not authenticity against an attacker
    who can also rewrite the manifest. Keep the pinned HTTPS snapshot trusted.
    """
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    validate_revision(manifest["revision"])
    if (manifest["schema_version"] != 1 or manifest["model_id"] != MODEL_ID
            or manifest["license_metadata"] != "apache-2.0"):
        raise ValueError("Unexpected model manifest")
    files = manifest["files"]
    if not set(MODEL_FILES).issubset(files) or not set(files).issubset((*MODEL_FILES, *OPTIONAL_FILES)):
        raise ValueError("Unexpected model file list")
    for name, expected_hash in files.items():
        if file_hash(directory / name) != expected_hash:
            raise ValueError("Model file hash mismatch")
    # Hugging Face local-dir bookkeeping is not loaded by SentenceTransformer.
    actual = {path.relative_to(directory).as_posix() for path in directory.rglob("*")
              if path.is_file() and ".cache" not in path.relative_to(directory).parts}
    if actual != set(files) | {MANIFEST}:
        raise ValueError("Unrecorded model files")
    modules = json.loads((directory / "modules.json").read_text(encoding="utf-8"))
    expected_modules = [
        ("sentence_transformers.models.Transformer", ""),
        ("sentence_transformers.models.Pooling", "1_Pooling"),
        ("sentence_transformers.models.Normalize", "2_Normalize"),
    ]
    if [(item["type"], item["path"]) for item in modules] != expected_modules:
        raise ValueError("Unexpected model modules")
    return manifest


class InputTooLongError(ValueError):
    """Never silently truncate a passage and then grade it as fully embedded."""


class LocalEncoder:
    def __init__(self, directory: Path):
        self.manifest = verify_model(directory)
        with model_environment(offline=True):
            library = importlib.import_module("sentence_transformers")
            self.model = library.SentenceTransformer(
                str(directory.resolve()), device="cpu", local_files_only=True,
                trust_remote_code=False, token=False,
                model_kwargs={"use_safetensors": True},
            )
        self.model.eval()
        self.dimension = self.model.get_sentence_embedding_dimension()
        if self.dimension != 384 or self.model.max_seq_length != 256:
            raise ValueError("Unexpected embedding dimension or sequence limit")

    def check_lengths(self, texts: list[str]) -> list[int]:
        with model_environment(offline=True):
            encoded = self.model.tokenizer(
                texts, add_special_tokens=True, truncation=False, padding=False,
            )
        lengths = [len(ids) for ids in encoded["input_ids"]]
        if any(length > self.model.max_seq_length for length in lengths):
            raise InputTooLongError("Input exceeds model limit; review chunking rather than truncating")
        return lengths

    def encode(self, texts: list[str]) -> list[list[float]]:
        self.check_lengths(texts)
        with model_environment(offline=True):
            vectors = self.model.encode(
                texts, batch_size=16, show_progress_bar=False, convert_to_numpy=True,
                normalize_embeddings=True, prompt="",
            )
        return vectors.tolist()

    def provenance(self) -> dict:
        packages = {}
        for name in ("sentence-transformers", "huggingface-hub", "transformers", "torch", "numpy"):
            try:
                packages[name] = version(name)
            except PackageNotFoundError:
                packages[name] = "not-installed"
        return {
            "manifest": self.manifest, "packages": packages, "device": "cpu",
            "dimension": self.dimension, "max_seq_length": self.model.max_seq_length,
            "normalization": "L2", "prompt": "", "batch_size": 16,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download the candidate ONLY on an approved personal machine.")
    parser.add_argument("--approve-personal-machine-download", action="store_true", required=True)
    parser.add_argument("--revision", required=True, help="Reviewed full 40-character commit SHA, not main")
    parser.add_argument("--model-dir", required=True, type=Path, help="New directory for the pinned model")
    args = parser.parse_args(argv)
    try:
        manifest = download_model(args.model_dir, args.revision, approved=args.approve_personal_machine_download)
    except Exception as exc:
        print(f"Model preparation failed ({type(exc).__name__}). See eval/LOCAL_RETRIEVAL.md; no insecure fallback.")
        return 2
    print(json.dumps({"model_id": manifest["model_id"], "revision": manifest["revision"],
                      "status": "downloaded_not_executed"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())