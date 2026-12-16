# Running the server on the HPC cluster

The server runs as a Slurm job on a compute node. Anyone on the campus network can reach it.

By default it runs the **HTTP API** (`SERVER=api` in `hpc.env`): other programs send a prompt and a JSON Schema to `POST /v1/generate` and get validated data back. Endpoints and examples are in [`api/README.md`](../../api/README.md). Set `SERVER=demo` to run the browser demo instead.

## First time

```bash
git clone <repo> && cd type-safe-llm/py-wrapper-library
bash deploy/hpc/setup.sh          # creates .venv-hpc, logs/ and deploy/hpc/hpc.env
nano deploy/hpc/hpc.env           # add GEMINI_API_KEY, etc.
```

If `setup.sh` complains about the Python version, run `module avail python` and edit the `module load` line.

## Start, find, stop

```bash
sbatch deploy/hpc/server.sbatch   # prints "Submitted batch job 12345"
squeue -u $USER                   # wait for state R (running)
head logs/typedllm-12345.out      # shows the URL, e.g. http://node07.cluster:8080
scancel 12345                     # stop it
```

## Things to know

- **The job ends at its time limit** (`--time` in `server.sbatch`, 8 hours by default), and so does the server. Raise it if the partition allows; submit again after it ends.
- **The node changes each time**, so check the log for the new URL after every submit.
- **Don't run the server on a login node.** Admins usually kill long-running processes there.
- **Anyone on the network can reach it, and your Gemini key pays for their calls.** Set `TYPEDLLM_API_TOKEN` in `hpc.env` so only people with the token can call the API (the demo has no token check). Keep the job running only while you need it.
- **Port taken?** Change `PORT` in `hpc.env`.

## Using a local Ollama model instead of Gemini

The job starts Ollama on the same node, and the API talks to it at `localhost:11434`. No API key is needed and there is no per-call cost.

**1. Install Ollama without root.** Pick one:

- **Container (easiest if the cluster has Apptainer; check with `which apptainer`):**
  ```bash
  apptainer pull $HOME/ollama.sif docker://ollama/ollama
  ```
- **Home-folder install:** download the Linux amd64 archive from https://github.com/ollama/ollama/releases into `~/ollama`, extract it there, and add `~/ollama/bin` to your `PATH` in `~/.bashrc`. Check that `ollama --version` works.

**2. Download the model on a login node.** Compute nodes often have no internet, so do this once on a login node:
```bash
export OLLAMA_MODELS=$HOME/ollama-models    # must match hpc.env
ollama serve > /dev/null 2>&1 &             # container: apptainer exec $HOME/ollama.sif ollama serve &
ollama pull llama3.2:3b                     # container: apptainer exec $HOME/ollama.sif ollama pull llama3.2:3b
kill %1                                     # stop the temporary server
```
Models are a few GB; if your home quota is small, use scratch or project space for `OLLAMA_MODELS`.

**3. Set `hpc.env`:**
```bash
SERVER=api
START_OLLAMA=1
OLLAMA_CMD=ollama                          # container: OLLAMA_CMD="apptainer exec --nv $HOME/ollama.sif ollama"
OLLAMA_MODELS=$HOME/ollama-models
OPENAI_BASE_URL=http://localhost:11434/v1
OPENAI_API_KEY=ollama
OPENAI_MODEL=llama3.2:3b
GEMINI_API_KEY=                            # leave empty to offer only the local model
```

**4. Ask for a GPU** by uncommenting `#SBATCH --gres=gpu:1` in `server.sbatch` (and setting `--partition` to a GPU partition if needed). It also runs on CPU, just much more slowly.

**5. Submit:** `sbatch deploy/hpc/server.sbatch`. The log shows `Ollama ready with llama3.2:3b`, then the URL. Callers send `"provider": "openai"`, or nothing, since it's the only provider configured.

If two jobs land on the same node, both Ollamas try to use port 11434; the second job will fail to start Ollama. Resubmit, or add `#SBATCH --exclusive`.
