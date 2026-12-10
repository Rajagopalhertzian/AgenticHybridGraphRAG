"""Dedicated Modal worker process for the external Redis/RQ queue.

Deploy the worker function with `modal deploy modal_worker.py`, then start an
active worker invocation using `modal run modal_worker.py`. RQ handles retry
scheduling and persisted queue state; restart the invocation after its 24-hour
Modal execution window.
"""
import modal

image=(
    modal.Image.debian_slim(python_version="3.12")
    .pip_install_from_requirements("backend/requirements.txt")
    .add_local_dir("backend/app",remote_path="/root/app")
)
worker_app=modal.App("hybridgraphrag-workers")

@worker_app.function(
    image=image,
    secrets=[modal.Secret.from_name("graphintel-secrets")],
    timeout=86400,
    scaledown_window=0,
)
def run_worker():
    import os,subprocess
    redis_url=os.environ.get("REDIS_URL")
    if not redis_url:
        raise RuntimeError("Set REDIS_URL in Modal secret graphintel-secrets")
    subprocess.run(["rq","worker","--url",redis_url,"--with-scheduler","ingestion","evaluation"],check=True)

@modal.local_entrypoint()
def main():
    run_worker.remote()
