#!/usr/bin/env bash
# One-time setup on the cluster: create a virtualenv and install the server.
# Run from anywhere on a login node:  bash deploy/hpc/setup.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VENV_DIR="${VENV_DIR:-$REPO_DIR/.venv-hpc}"

# Load a Python 3.11+ module if the cluster uses environment modules.
# Run `module avail python` to see the names; change this line to match.
if command -v module >/dev/null 2>&1; then
    module load python/3.11 2>/dev/null || echo "note: 'module load python/3.11' failed; using $(command -v python3)"
fi

PY="${PYTHON:-python3}"
"$PY" -c 'import sys; assert sys.version_info >= (3, 11), f"need Python 3.11+, found {sys.version}"'

"$PY" -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install -e "$REPO_DIR[demo,gemini,openai,ollama]"

# Slurm does not create the log folder itself; the job fails silently without it.
mkdir -p "$REPO_DIR/logs"

if [ ! -f "$REPO_DIR/deploy/hpc/hpc.env" ]; then
    cp "$REPO_DIR/deploy/hpc/hpc.env.example" "$REPO_DIR/deploy/hpc/hpc.env"
    chmod 600 "$REPO_DIR/deploy/hpc/hpc.env"
    echo "Created deploy/hpc/hpc.env. Put your API keys in it."
fi

echo "Done. Start the server with:  sbatch deploy/hpc/server.sbatch"
