#!/usr/bin/env python3
"""Build-time, offline preservation of image CLIs before installing dispatchers."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

TOOLS = ('claude', 'codex')


def exists(path):
    return os.path.lexists(path)


def version(path, environment):
    try:
        result = subprocess.run([str(path), '--version'], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, timeout=30, check=True, env=environment)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f'CLI version check failed at {path}; unsupported image launcher layout') from exc
    value = result.stdout.strip()
    if not value:
        raise ValueError(f'CLI version check returned no version at {path}')
    return value


def install(root=Path('/')):
    destination = root/'opt/fenced-tools/image-bin'
    launcher = root/'usr/local/libexec/fenced-agent-cli-launcher'
    if exists(destination):
        raise ValueError('Agent CLI home support already installed (image-bin exists); use the original source image')
    if not launcher.is_file():
        raise ValueError('Missing Fenced agent CLI launcher')
    originals = {}
    # Validate both entries and all reserved paths before changing either tool.
    for tool in TOOLS:
        source = next((root/d/tool for d in ('usr/local/bin','usr/bin')
                       if (root/d/tool).is_file() and os.access(root/d/tool, os.X_OK)), None)
        if source is None:
            raise ValueError(f'Missing executable {tool} in /usr/local/bin or /usr/bin')
        if source.resolve() == launcher.resolve():
            raise ValueError(f'{tool} already uses the Fenced launcher; use the original source image')
        local = root/'usr/local/bin'/tool
        if source != local and exists(local):
            raise ValueError(f'Refusing to overwrite unavailable launcher {local}')
        sidecar = source.with_name('.fenced-image-'+tool)
        if exists(sidecar):
            raise ValueError(f'Refusing to overwrite preserved executable {sidecar}')
        originals[tool] = (source, sidecar)
    # Never use an image's existing home/config for version validation.
    with tempfile.TemporaryDirectory(prefix='fenced-cli-versions-') as home:
        environment = dict(os.environ, HOME=home, XDG_CONFIG_HOME=home+'/.config',
                           XDG_CACHE_HOME=home+'/.cache', CLAUDE_CONFIG_DIR=home+'/.claude',
                           CODEX_HOME=home+'/.codex')
        before = {tool:version(source, environment) for tool,(source,_) in originals.items()}
        destination.mkdir(parents=True)
        launcher.chmod(0o755)
        for tool,(source, sidecar) in originals.items():
            fallback = destination/tool
            if source.is_symlink():
                # Preserve the package location: Node import.meta.url/require and
                # native sibling libraries must keep resolving beside the package.
                fallback.symlink_to(source.resolve())
                source.unlink()
            else:
                # Executing via an image-bin symlink changes shell $0/dirname.
                # Keep the original in its directory and exec that absolute path.
                source.rename(sidecar)
                fallback.write_text('#!/bin/sh\nexec '+shlex.quote(str(sidecar))+' "$@"\n')
                fallback.chmod(0o755)
            source.symlink_to(launcher)
            local = root/'usr/local/bin'/tool
            if local != source:
                local.parent.mkdir(parents=True, exist_ok=True)
                local.symlink_to(launcher)
        for tool in TOOLS:
            for path in (destination/tool, root/'usr/local/bin'/tool):
                if version(path, environment) != before[tool]:
                    raise ValueError(f'{tool} changed version after relocation; unsupported image launcher layout')
        return before


if __name__ == '__main__':
    try:
        print(json.dumps(install(), sort_keys=True))
    except ValueError as exc:
        raise SystemExit(str(exc))
