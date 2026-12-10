"""Download the LAYA checkpoints used by Arya into Hugging Face's persistent cache."""

from typing import List, Optional, Tuple


REPOSITORY = "convaiinnovations/laya"
CHECKPOINTS: Tuple[Tuple[str, Optional[str]], ...] = (
    ("english", None),
    ("multilingual", "multilingual"),
)
FILES = (
    "rl_agent_config.json",
    "model.safetensors",
    "tokenizer/*",
    "encoder/*",
)


def main() -> None:
    try:
        from huggingface_hub import snapshot_download
        from huggingface_hub.constants import HF_HUB_CACHE
    except ImportError as exc:
        raise SystemExit(
            "huggingface_hub is missing. Install the backend requirements first."
        ) from exc

    print(f"LAYA files will be cached under: {HF_HUB_CACHE}")
    for name, subfolder in CHECKPOINTS:
        prefix = f"{subfolder}/" if subfolder else ""
        allow_patterns: List[str] = [prefix + filename for filename in FILES]
        print(f"\nDownloading the {name} checkpoint from {REPOSITORY}...")
        snapshot_path = snapshot_download(
            repo_id=REPOSITORY,
            allow_patterns=allow_patterns,
        )
        print(f"Cached {name} checkpoint: {snapshot_path}")

    print("\nLAYA checkpoints are cached. The backend can reuse these files on future runs.")


if __name__ == "__main__":
    main()
