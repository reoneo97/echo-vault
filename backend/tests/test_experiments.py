"""Live A/B tagging + metrics, and blind side-by-side comparisons."""
import json
from collections import Counter
from unittest.mock import AsyncMock, patch

import pytest

from app import comparisons, experiments, jobs
from app.prompt_registry import parse_ref
from app.schemas import FlashcardPair
from tests.test_server_jobs import NOTE, ev, run_job, vault, write_log  # noqa: F401 — fixture

PROMPTS = {"echovault-flashcard-generator@production": ("PROMPT ONE", "1"),
           "echovault-flashcard-generator@candidate": ("PROMPT TWO", "2"),
           "echovault-flashcard-generator/1": ("PROMPT ONE", "1"),
           "echovault-flashcard-generator/2": ("PROMPT TWO", "2")}
ARMS = [experiments.ArmSpec(prompt="echovault-flashcard-generator@production", model="m/one"),
        experiments.ArmSpec(prompt="echovault-flashcard-generator@candidate", model="m/one")]


@pytest.fixture(autouse=True)
def registry(monkeypatch):
    experiments._prompt_cache.clear()
    with patch("app.prompt_registry.fetch_prompt", side_effect=lambda ref: PROMPTS[ref]):
        yield


def by_variant(**kw):
    v = kw["variant"]
    kw["meta"].update(model_used=v.model + "-2026", input_tokens=10, output_tokens=5)
    n = 1 if v.prompt_text == "PROMPT ONE" else 2
    return [FlashcardPair(question=f"{v.prompt_text} q{i}", answer="ans") for i in range(n)]


def test_parse_ref():
    assert parse_ref("p@production") == ("p", "production", None)
    assert parse_ref("p/3") == ("p", None, "3")
    assert parse_ref("p") == ("p", None, None)
    with pytest.raises(ValueError):
        parse_ref("p@a/3")


def test_assign_arm_is_stable_and_balanced():
    paths = [f"knowledge/n{i}.md" for i in range(400)]
    first = [experiments.assign_arm("live-x", "job1", p) for p in paths]
    assert first == [experiments.assign_arm("live-x", "job1", p) for p in paths]
    counts = Counter(first)
    assert 160 < counts["A"] < 240
    # a different job re-randomizes
    assert first != [experiments.assign_arm("live-x", "job2", p) for p in paths]


def test_two_proportion_p():
    assert experiments.two_proportion_p(0, 0, 1, 2) is None
    assert experiments.two_proportion_p(50, 100, 50, 100) == pytest.approx(1.0)
    assert experiments.two_proportion_p(90, 150, 115, 150) < 0.01


@pytest.mark.anyio
async def test_live_experiment_tags_staged_cards(vault, tmp_path):
    _, store = vault
    exp = experiments.start(experiments.LiveRequest(name="v1 vs v2", arms=ARMS))
    assert exp["arms"]["B"]["pinned"] == "echovault-flashcard-generator/2"  # pinned at start
    with pytest.raises(ValueError):
        experiments.start(experiments.LiveRequest(arms=ARMS))
    with patch("app.agents.orchestrator.run_pipeline", new=AsyncMock(side_effect=by_variant)) as rp, \
         patch("mlflow.set_experiment"):
        job = await run_job(jobs.JobRequest(paths=["knowledge/ml/rope.md"]), tmp_path)
    assert job.status == "done", job
    arm = experiments.assign_arm(exp["id"], job.id, "knowledge/ml/rope.md")
    assert rp.call_args.kwargs["variant"].prompt_text == ("PROMPT ONE" if arm == "A" else "PROMPT TWO")
    staged = json.loads((store / "staged_queue.json").read_text())["pending"]
    assert staged and all(s["variant"]["arm"] == arm and s["variant"]["experiment"] == exp["id"] for s in staged)
    assert staged[0]["variant"]["model_used"] == "m/one-2026"
    assert experiments.current()["notes_run"][arm] == 1
    stopped = experiments.stop()
    assert stopped["status"] == "stopped" and experiments.current() is None
    assert experiments.find(exp["id"])["id"] == exp["id"]


@pytest.mark.anyio
async def test_generation_without_live_experiment_uses_live_prompt(vault, tmp_path):
    with patch("app.agents.orchestrator.run_pipeline", new=AsyncMock(return_value=[])) as rp, \
         patch("mlflow.set_experiment"):
        await run_job(jobs.JobRequest(paths=["knowledge/ml/rope.md"]), tmp_path)
    assert rp.call_args.kwargs["variant"] is None


def test_metrics_per_arm(vault):
    _, store = vault
    exp = {"id": "live-1", "target_per_arm": 3, "notes_run": {"A": 2, "B": 1}, "empty_notes": {"A": 1, "B": 0}}
    tag = lambda arm: {"experiment": "live-1", "arm": arm}  # noqa: E731
    archive = [
        {"card_id": "a1", "decision": "accept", "reasons": ["great"], "item": {"id": "a1", "variant": tag("A")}},
        {"card_id": "a2", "decision": "reject", "reasons": ["too-easy"], "item": {"id": "a2", "variant": tag("A")}},
        {"card_id": "b1", "decision": "accept", "reasons": [], "item": {"id": "b1", "variant": tag("B")}},
        {"card_id": "x", "decision": "accept", "reasons": [], "item": {"id": "x", "variant": {"experiment": "other", "arm": "A"}}},
    ]
    (store / "staged_archive.jsonl").write_text("".join(json.dumps(r) + "\n" for r in archive))
    (store / "staged_queue.json").write_text(json.dumps({"version": 1, "pending": [
        {"id": "b2", "variant": tag("B")}, {"id": "b3", "variant": tag("B")}, {"id": "plain"}]}))
    write_log(store, "phone", [
        ev("accept", "b2", reasons=["great"])[0],
        ev("edit", "b1", seq=2, fields={"question": "better?"})[0],
        ev("review", "b1", seq=3, quality=1)[0], ev("review", "b1", seq=4, ts="2026-12-03T10:00:00.000Z", quality=4)[0],
        ev("review", "a1", seq=5, quality=4)[0],
    ])
    m = experiments.metrics(exp, store)
    A, B = m["arms"]["A"], m["arms"]["B"]
    assert (A["cards"], A["accepted"], A["rejected"], A["pending"]) == (2, 1, 1, 0)
    assert (B["cards"], B["accepted"], B["rejected"], B["pending"]) == (3, 2, 0, 1)
    assert A["accept_rate"] == 0.5 and B["accept_rate"] == 1.0
    assert B["edited"] == 1 and B["edit_rate"] == 0.5
    assert A["reasons"] == {"great": 1, "too-easy": 1} and B["reasons"] == {"great": 1}
    assert B["again_rate"] == 0.5 and A["again_rate"] == 0.0
    assert A["notes"] == 2 and A["empty_notes"] == 1 and A["accepted_per_note"] == 0.5
    assert m["ready"] is False and m["accept_p_value"] is not None


# ── comparisons ───────────────────────────────────────────────────────────────

async def run_comparison(tmp_path, paths, judge="1"):
    arms = {label: experiments.pin(spec) for label, spec in zip(experiments.ARMS, ARMS)}
    mgr = jobs.JobManager(tmp_path / "jobs.json")
    job = mgr.submit(jobs.JobRequest(kind="compare", paths=paths, arms=ARMS, max_cards=3), start=False)
    comparisons.create(job.id, "", paths, arms, 3)
    with patch("app.agents.orchestrator.run_pipeline", new=AsyncMock(side_effect=by_variant)), \
         patch("app.comparisons._judge", new=AsyncMock(return_value={"winner": judge, "reason": "because"})), \
         patch("mlflow.set_experiment"):
        mgr.enqueue(job)
        import asyncio
        for _ in range(200):
            await asyncio.sleep(0.02)
            if job.status not in ("queued", "running"):
                break
    await mgr.stop()
    return job


def test_compare_request_needs_two_arms():
    with pytest.raises(ValueError):
        jobs.JobRequest(kind="compare", paths=["knowledge/a.md"], arms=ARMS[:1])
    with pytest.raises(ValueError):
        jobs.JobRequest(kind="compare", paths=[], arms=ARMS)


@pytest.mark.anyio
async def test_comparison_is_blind_until_revealed(vault, tmp_path):
    root, store = vault
    (root / "knowledge/ml/two.md").write_text("# Two\n" + "words " * 50)
    job = await run_comparison(tmp_path, ["knowledge/ml/rope.md", "knowledge/ml/two.md"])
    assert job.status == "done", job
    assert not (store / "staged_queue.json").exists()  # nothing staged
    comp = comparisons.load(job.id)
    view = comparisons.blind_view(comp)
    blob = json.dumps(view)
    assert view["status"] == "done" and "arms" not in view and "summary" not in view
    for secret in ("m/one", "production", "candidate", "seconds", "judge", '"A"', '"B"', "order"):
        assert secret not in blob, secret
    note = view["notes"][0]
    assert note["content"] == NOTE and set(note["runs"]) == {"1", "2"}
    sizes = {side: len(r["cards"]) for side, r in note["runs"].items()}
    assert sorted(sizes.values()) == [1, 2]

    # Vote Run with the larger set on note 0, tie on note 1; keep only the first card of each set
    big = max(sizes, key=sizes.get)
    comparisons.vote(job.id, 0, comparisons.Vote(winner=big, keep={"1": [True, False], "2": [True, False]}))
    comparisons.vote(job.id, 1, comparisons.Vote(winner="tie", comment="  same  "))
    with patch("app.comparisons._log", return_value={"A": {"run_id": "r1"}, "B": {"run_id": "r2"}}) as log:
        revealed = comparisons.blind_view(comparisons.reveal(job.id))
    log.assert_called_once()
    s = revealed["summary"]
    assert s["arms"]["B"]["human_wins"] == 1 and s["arms"]["A"]["human_wins"] == 0 and s["human_ties"] == 1
    assert s["arms"]["A"]["shown"] == 2 and s["arms"]["B"]["shown"] == 4
    assert s["arms"]["A"]["kept"] == 1 and s["arms"]["B"]["kept"] == 1
    # The judge always picked Run 1: on note 0 it agrees only if Run 1 was arm B; on note 1 the human's
    # tie counts as a disagreement
    order0 = comparisons.load(job.id)["notes"][0]["order"]
    assert s["judge_agreement"] == (0.5 if order0[0] == "B" else 0.0) and s["judge_agreement_n"] == 2
    assert revealed["arms"]["A"]["prompt_version"] == "1" and revealed["mlflow_runs"]["B"] == {"run_id": "r2"}
    assert revealed["notes"][0]["judge"]["winner"] == "1" and revealed["notes"][1]["vote"]["comment"] == "same"
    assert {r["arm"] for r in revealed["notes"][0]["runs"].values()} == {"A", "B"}
    with pytest.raises(PermissionError):
        comparisons.vote(job.id, 0, comparisons.Vote(winner="1"))
    assert comparisons.list_view()[0]["voted"] == 2


def test_comparison_routes(client):
    assert client.post("/jobs", json={"kind": "compare", "paths": [], "arms": []}).status_code == 422
    assert client.get("/comparisons/nope").status_code == 404
    assert client.get("/comparisons").json() == {"comparisons": []}
