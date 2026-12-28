"""Log MLflow runs over REST (the server has only the slim mlflow-tracing client, which can't log runs)."""
from __future__ import annotations

import json
import time

import httpx

from .config import settings

MAX_PARAM = 6000  # MLflow's param value limit


def _post(path: str, body: dict) -> dict:
    url = settings.mlflow_tracking_uri.rstrip("/") + "/api/2.0/mlflow" + path
    resp = httpx.post(url, json=body, timeout=15, follow_redirects=True)
    resp.raise_for_status()
    return resp.json() if resp.content else {}


def experiment_id(name: str) -> str:
    url = settings.mlflow_tracking_uri.rstrip("/") + "/api/2.0/mlflow/experiments/get-by-name"
    resp = httpx.get(url, params={"experiment_name": name}, timeout=15, follow_redirects=True)
    if resp.status_code == 200:
        return resp.json()["experiment"]["experiment_id"]
    return _post("/experiments/create", {"name": name})["experiment_id"]


def log_run(experiment: str, run_name: str, *, params: dict, metrics: dict, tags: dict,
            text_artifacts: dict[str, object] | None = None) -> dict:
    """Create a finished run; returns {experiment_id, run_id}. `text_artifacts` (name -> JSON-able) go up
    through the artifact proxy; a failure there doesn't lose the run."""
    now = int(time.time() * 1000)
    exp_id = experiment_id(experiment)
    run = _post("/runs/create", {
        "experiment_id": exp_id, "run_name": run_name, "start_time": now,
        "tags": [{"key": "mlflow.runName", "value": run_name}],
    })["run"]["info"]
    run_id = run["run_id"]
    _post("/runs/log-batch", {
        "run_id": run_id,
        "params": [{"key": k, "value": str(v)[:MAX_PARAM]} for k, v in params.items()],
        "metrics": [{"key": k, "value": float(v), "timestamp": now, "step": 0}
                    for k, v in metrics.items() if v is not None],
        "tags": [{"key": k, "value": str(v)} for k, v in tags.items()],
    })
    for name, obj in (text_artifacts or {}).items():
        try:
            _put_artifact(run["artifact_uri"], name, obj)
        except Exception:  # noqa: BLE001 — artifacts are a nice-to-have
            pass
    _post("/runs/update", {"run_id": run_id, "status": "FINISHED", "end_time": int(time.time() * 1000)})
    return {"experiment_id": exp_id, "run_id": run_id}


def _put_artifact(artifact_uri: str, name: str, obj: object) -> None:
    # Proxied artifact storage: artifact_uri looks like mlflow-artifacts:/<exp>/<run>/artifacts
    prefix = "mlflow-artifacts:"
    if not artifact_uri.startswith(prefix):
        return
    path = artifact_uri[len(prefix):].lstrip("/")
    url = f"{settings.mlflow_tracking_uri.rstrip('/')}/api/2.0/mlflow-artifacts/artifacts/{path}/{name}"
    body = obj if isinstance(obj, str) else json.dumps(obj, indent=1, ensure_ascii=False)
    httpx.put(url, content=body.encode(), timeout=30, follow_redirects=True).raise_for_status()
