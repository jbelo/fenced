#!/bin/sh
# Image entry point only; never replace the provider-managed home launcher.
set -eu
tool=${0##*/}
case "$tool" in claude|codex) ;; *) echo 'Unknown agent CLI launcher' >&2; exit 2;; esac
home_cli="$HOME/.local/bin/$tool"
image_cli="/opt/fenced-tools/image-bin/$tool"
# Avoid recursion from a home link pointing back to this image launcher.
if [ -x "$home_cli" ] && [ "$(readlink -f "$home_cli")" != "$(readlink -f "$0")" ]; then
    exec "$home_cli" "$@"
fi
if [ "${1:-}" = update ]; then
    if [ "$tool" = claude ]; then
        echo 'Claude home copy missing; run claude install latest, then claude update.' >&2
    else
        echo 'Codex home copy missing; run: curl -fsSL https://chatgpt.com/codex/install.sh | CODEX_NON_INTERACTIVE=1 sh' >&2
    fi
    exit 1
fi
echo "Fenced: $tool uses the pinned image copy; home install is missing. See ~/.local/state/fenced/agent-clis/install.log." >&2
exec "$image_cli" "$@"
