#!/usr/bin/env bash
# Run the typed-llm server as a Slurm job.
#   sbatch deploy/hpc/server.sbatch          (from the py-wrapper-library folder)
# The URL is printed at the top of the job's log: logs/typedllm-<jobid>.out
#
# Change the partition, time and resources to match your cluster (`sinfo` lists partitions).
# For Ollama on a GPU, uncomment the --gres line and set START_OLLAMA=1 in hpc.env.
#SBATCH --job-name=typedllm
#SBATCH --output=logs/typedllm-%j.out
#SBATCH --time=08:00:00
#SBATCH --cpus-per-task=2
#SBATCH --mem=4G
##SBATCH --partition=general
##SBATCH --gres=gpu:1
set -euo pipefail

REPO_DIR="${SLURM_SUBMIT_DIR:-$(pwd)}"
cd "$REPO_DIR"
VENV_DIR="${VENV_DIR:-$REPO_DIR/.venv-hpc}"

# Export every variable in hpc.env to the server.
set -a
# shellcheck disable=SC1091
source deploy/hpc/hpc.env
set +a
PORT="${PORT:-8080}"

if [ "${START_OLLAMA:-0}" = "1" ]; then
    # OLLAMA_CMD is "ollama" for a home-folder install, or e.g.
    # "apptainer exec --nv $HOME/ollama.sif ollama" for the container.
    read -r -a OLLAMA <<< "${OLLAMA_CMD:-ollama}"
    command -v "${OLLAMA[0]}" >/dev/null || { echo "START_OLLAMA=1 but '${OLLAMA[0]}' is not on PATH"; exit 1; }
    mkdir -p "$OLLAMA_MODELS"
    "${OLLAMA[@]}" serve > "logs/ollama-${SLURM_JOB_ID:-local}.out" 2>&1 &
    OLLAMA_PID=$!
    trap 'kill $OLLAMA_PID 2>/dev/null || true' EXIT
    for _ in $(seq 1 60); do
        curl -sf http://localhost:11434/api/version >/dev/null && break
        sleep 1
    done
    curl -sf http://localhost:11434/api/version >/dev/null || { echo "Ollama did not start; see logs/ollama-*.out"; exit 1; }

    if [ "${SERVER:-api}" = "api" ]; then MODEL="$OPENAI_MODEL"; else MODEL="$LIVE_MODEL"; fi
    # Pull only if missing: compute nodes often have no internet, so pull on a login node first.
    if ! "${OLLAMA[@]}" show "$MODEL" >/dev/null 2>&1; then
        "${OLLAMA[@]}" pull "$MODEL" || { echo "Model '$MODEL' is missing and could not be downloaded here. Pull it on a login node (see deploy/hpc/README.md)."; exit 1; }
    fi
    echo " Ollama ready with $MODEL"
fi

echo "=================================================="
echo " typed-llm server on node $(hostname)"
echo " Open: http://$(hostname -f):${PORT}"
echo " or:   http://$(hostname -I | awk '{print $1}'):${PORT}"
echo " Stop: scancel ${SLURM_JOB_ID:-<jobid>}"
echo "=================================================="

# SERVER=api runs the HTTP API (api/app.py); SERVER=demo runs the browser demo.
case "${SERVER:-api}" in
    api)  APP=api.app:app ;   echo " API docs: http://$(hostname -f):${PORT}/docs" ;;
    demo) APP=demo_ui.app:app ;;
    *)    echo "SERVER must be 'api' or 'demo', got '${SERVER}'"; exit 1 ;;
esac

# 0.0.0.0 so other machines on the network can reach it (the apps' own entry points bind to localhost only).
"$VENV_DIR/bin/python" -m uvicorn "$APP" --host 0.0.0.0 --port "$PORT"
