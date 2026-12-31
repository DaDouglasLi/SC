from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def scoped(path: str | Path, base: Path = ROOT) -> Path:
    target = (base / path).resolve()
    # Windows realpath may return the extended local-drive spelling while
    # nested directories are created concurrently. Normalize only that spelling,
    # after resolving junctions; never strip UNC/device prefixes.
    if os.name == 'nt' and re_extended_local_path(str(target)):
        target = Path(str(target)[4:])
    if not target.is_relative_to(ROOT) or target == ROOT:
        raise ValueError(f"Path must remain inside sc: {target}")
    return target


def re_extended_local_path(value: str) -> bool:
    return (len(value) >= 7 and value.startswith('\\\\?\\') and value[4].isalpha()
            and value[5:7] == ':\\')


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, data) -> None:
    path = scoped(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def digest(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def local_env() -> dict[str, str]:
    env = dict(os.environ)
    for key, relative in {
        "HF_HOME": ".local/cache/huggingface", "UV_CACHE_DIR": ".local/cache/uv",
        "TORCH_HOME": ".local/cache/torch", "XDG_CACHE_HOME": ".local/cache",
        "TEMP": ".local/tmp", "TMP": ".local/tmp",
        "PLAYWRIGHT_BROWSERS_PATH": ".local/browsers",
        "MPLCONFIGDIR": ".local/cache/matplotlib", "NUMBA_CACHE_DIR": ".local/cache/numba",
        "TRITON_CACHE_DIR": ".local/cache/triton", "TORCHINDUCTOR_CACHE_DIR": ".local/cache/torchinductor",
        "NODE_COMPILE_CACHE": ".local/cache/node",
    }.items():
        target = scoped(relative)
        target.mkdir(parents=True, exist_ok=True)
        env[key] = str(target)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", HF_HUB_DISABLE_TELEMETRY="1",
               WANDB_MODE="disabled", GRADIO_ANALYTICS_ENABLED="False")
    return env


def load_project(path: str | Path):
    folder = scoped(path)
    config = read_json(folder / "project.json")
    episode = read_json(scoped(config["script"], folder))
    lines = [line for scene in episode["scenes"] for line in scene["lines"]]
    ids = [line["id"] for line in lines]
    if len(ids) != len(set(ids)) or not lines:
        raise ValueError("Empty script or duplicate line IDs")
    import re
    if any(not re.fullmatch(r"[A-Za-z0-9_-]+", i) for i in ids):
        raise ValueError("Unsafe line ID")
    actors = config["actors"]
    if any(line["speaker"] not in actors for line in lines):
        raise ValueError("Unknown speaker")
    quote_file = config.get("quote_file")
    if quote_file:
        quote = scoped(quote_file, folder).read_text(encoding="utf-8").strip()
        actual = "".join(line["text_ja"] for line in lines if line.get("kind") == "verbatim_reading")
        if quote != actual:
            raise ValueError("Verbatim reading differs from locked source")
    if episode["fps"] != config["fps"]:
        raise ValueError("Script and project FPS differ")
    if config.get('render_backend') == 'enza-native':
        from .contracts import validate_native
        validate_native(folder, config, episode, lines)
    return folder, config, episode, lines
