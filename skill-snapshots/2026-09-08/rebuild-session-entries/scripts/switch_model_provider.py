#!/usr/bin/env python3
"""Safely switch Codex defaults without rewriting any existing task history."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import tempfile


DEFAULT_CONFIG = Path(
    os.environ.get("CODEX_HOME") or (Path.home() / ".codex")
) / "config.toml"
BUILTIN_PROVIDERS = {"openai"}
PROVIDER_SECTION_RE = re.compile(
    r'^\s*\[model_providers\.(?:"([^"]+)"|([^\].]+))\]\s*(?:#.*)?$'
)
TOP_LEVEL_SETTING_RE = re.compile(r"^\s*([A-Za-z0-9_-]+)\s*=")


def registered_providers(text):
    providers = set(BUILTIN_PROVIDERS)
    for line in text.splitlines():
        match = PROVIDER_SECTION_RE.match(line)
        if match:
            providers.add(match.group(1) or match.group(2))
    return providers


def render_string(value):
    return json.dumps(value, ensure_ascii=False)


def update_top_level_settings(text, settings):
    lines = text.splitlines(keepends=True)
    first_section = next(
        (index for index, line in enumerate(lines) if line.lstrip().startswith("[")),
        len(lines),
    )
    updated = set()
    for index in range(first_section):
        match = TOP_LEVEL_SETTING_RE.match(lines[index])
        if not match or match.group(1) not in settings:
            continue
        key = match.group(1)
        newline = "\n" if lines[index].endswith("\n") else ""
        lines[index] = "{} = {}{}".format(key, render_string(settings[key]), newline)
        updated.add(key)

    missing = [key for key in settings if key not in updated]
    if missing:
        insertion = ["{} = {}\n".format(key, render_string(settings[key])) for key in missing]
        if first_section and lines[first_section - 1].strip():
            insertion.append("\n")
        lines[first_section:first_section] = insertion
    return "".join(lines)


def atomic_text_write(path, text):
    path = Path(path)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        shutil.copymode(path, temp_name)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def switch_provider(config_path, provider, model=None, reasoning_effort=None):
    config_path = Path(config_path)
    before = config_path.read_text(encoding="utf-8")
    available = registered_providers(before)
    if provider not in available:
        raise ValueError(
            "provider {!r} is not registered; available providers: {}".format(
                provider,
                ", ".join(sorted(available)),
            )
        )

    settings = {"model_provider": provider}
    if model is not None:
        settings["model"] = model
    if reasoning_effort is not None:
        settings["model_reasoning_effort"] = reasoning_effort
    after = update_top_level_settings(before, settings)
    if after != before:
        atomic_text_write(config_path, after)
    return {
        "config": str(config_path),
        "provider": provider,
        "model": model,
        "reasoning_effort": reasoning_effort,
        "available_providers": sorted(available),
        "changed": after != before,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Switch the default Codex provider without touching existing task history."
    )
    parser.add_argument("--provider", required=True)
    parser.add_argument("--model")
    parser.add_argument("--reasoning-effort")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args()
    result = switch_provider(
        args.config,
        provider=args.provider,
        model=args.model,
        reasoning_effort=args.reasoning_effort,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
