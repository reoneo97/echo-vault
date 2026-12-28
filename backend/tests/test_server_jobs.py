"""Server-side generation: queue compaction, note reading, jobs, notes/jobs routes, tutor deck tools."""
import asyncio
import hashlib
import base64
import json
from unittest.mock import AsyncMock, patch

import pytest

from app import jobs, notes, staged_compact
from app.config import settings
from app.schemas import FlashcardPair
from app.tools import card_store
from review_app.events import parse_event

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=")
NOTE = "---\ntags: [ml, attention]\n---\n# RoPE\n" + "rotary position embedding words " * 30 + "\n![[rope.png]]\n"


@pytest.fixture
def vault(tmp_path, monkeypatch):
    root = tmp_path / "notes"
    store = tmp_path / "EchoVault"
    (store / "reviews").mkdir(parents=True)
    (root / "knowledge/ml").mkdir(parents=True)
    (root / "attachments").mkdir()
    (root / "knowledge/ml/rope.md").write_text(NOTE)
    (root / "knowledge/ml/stub.md").write_text("# too short")
    (root / "attachments/rope.png").write_bytes(PNG)
    monkeypatch.setattr(settings, "echovault_store_path", str(store))
    monkeypatch.setattr(settings, "echovault_vault_path", str(root))
    monkeypatch.setattr(settings, "job_sync_wait_seconds", 1)
    monkeypatch.setattr(jobs, "POLL_SYNC_SECONDS", 0.05)
    return root, store


def ev(type_, card_id, ts="2026-12-01T10:00:00.000Z", device="phone", seq=1, **extra):
    raw = {"v": 1, "id": f"{type_}-{card_id}-{device}-{seq}", "type": type_, "card_id": card_id, "ts": ts,
           "day": ts[:10], "device": device, "seq": seq, **extra}
    e = parse_event(raw)
    assert e is not None, raw
    return raw, e


def write_log(store, device, raws):
    with (store / "reviews" / f"{device}.jsonl").open("a") as fh:
        for r in raws:
            fh.write(json.dumps(r) + "\n")


# ── compaction ────────────────────────────────────────────────────────────────

def test_plan_compaction_rules():
    queue = [{"id": i, "question": i} for i in ("undecided", "rejected", "accepted", "folded", "deleted")]
    events = [ev("reject", "rejected", reasons=["vague"], comment="meh")[1],
              ev("accept", "accepted")[1], ev("accept", "deleted")[1],
              ev("delete", "deleted", ts="2026-12-02T10:00:00.000Z")[1]]
    keep, archived = staged_compact.plan_compaction(queue, {"folded"}, events)
    assert [k["id"] for k in keep] == ["undecided", "accepted"]  # accepted waits for the plugin fold
    got = {a["card_id"]: a for a in archived}
    assert {k: v["decision"] for k, v in got.items()} == {"rejected": "reject", "folded": "accept", "deleted": "accept"}
    assert got["rejected"]["reasons"] == ["vague"] and got["rejected"]["comment"] == "meh"
    assert got["rejected"]["decided_on"] == "phone" and got["folded"]["decided_at"] is None
    assert got["rejected"]["item"] == {"id": "rejected", "question": "rejected"}


def test_earliest_decision_wins_in_compaction():
    queue = [{"id": "c"}]
    events = [ev("accept", "c", ts="2026-12-02T10:00:00.000Z", device="mac")[1],
              ev("reject", "c", ts="2026-12-01T10:00:00.000Z")[1]]
    keep, archived = staged_compact.plan_compaction(queue, set(), events)
    assert keep == [] and archived[0]["decision"] == "reject"


def test_compact_rewrites_queue_and_appends_archive(vault):
    _, store = vault
    (store / "staged_queue.json").write_text(json.dumps({"version": 1, "pending": [{"id": "a"}, {"id": "b"}]}))
    (store / "staged_archive.jsonl").write_text('{"card_id": "old"}\n')
    write_log(store, "phone", [ev("reject", "a")[0]])
    assert staged_compact.compact(store) == 1
    assert [p["id"] for p in json.loads((store / "staged_queue.json").read_text())["pending"]] == ["b"]
    lines = (store / "staged_archive.jsonl").read_text().splitlines()
    assert json.loads(lines[0]) == {"card_id": "old"} and json.loads(lines[1])["card_id"] == "a"
    assert staged_compact.compact(store) == 0  # idempotent


# ── notes ─────────────────────────────────────────────────────────────────────

def test_resolve_note_refuses_escapes(vault):
    for bad in ("../secret.md", "/etc/passwd.md", "knowledge/x.txt", "", "knowledge/../../x.md"):
        with pytest.raises(notes.NoteError):
            notes.resolve_note(bad)
    assert notes.resolve_note("knowledge/ml/rope.md").name == "rope.md"


def test_tags_and_images(vault):
    root, _ = vault
    assert notes.frontmatter_tags(NOTE) == ["ml", "attention"]
    assert notes.frontmatter_tags("---\ntags:\n  - a\n  - b\n---\n") == ["a", "b"]
    imgs = notes.resolve_images(NOTE, root / "knowledge/ml/rope.md")
    assert [(i.filename, i.media_type) for i in imgs] == [("attachments/rope.png", "image/png")]
    assert notes.resolve_images("![](../../../../etc/x.png)", root / "knowledge/ml/rope.md") == []


def test_list_notes_marks_status(vault):
    listed = {n.path: n.status for n in notes.list_notes()}
    assert listed == {"knowledge/ml/rope.md": "new"}  # stub is under the word minimum
    card_store.record_processed("knowledge/ml/rope.md", NOTE)
    assert {n.path: n.status for n in notes.list_notes()} == {"knowledge/ml/rope.md": "processed"}


# ── jobs ──────────────────────────────────────────────────────────────────────

def fake_cards(**kw):
    return [FlashcardPair(question=f"Q about {kw['source_note']}", answer="A")]


async def run_job(req: jobs.JobRequest, tmp_path) -> jobs.Job:
    mgr = jobs.JobManager(tmp_path / "jobs.json")
    job = mgr.submit(req)
    for _ in range(200):
        await asyncio.sleep(0.02)
        if job.status not in ("queued", "running"):
            break
    await mgr.stop()
    return job


@pytest.mark.anyio
async def test_generate_job_stages_cards_and_records_manifest(vault, tmp_path):
    _, store = vault
    with patch("app.agents.orchestrator.run_pipeline", new=AsyncMock(side_effect=fake_cards)) as rp, \
         patch("mlflow.set_experiment"):
        job = await run_job(jobs.JobRequest(paths=["knowledge/ml/rope.md"], source="plugin"), tmp_path)
    assert job.status == "done", job
    assert job.total_cards == 1 and job.notes[0].status == "done"
    kw = rp.call_args.kwargs
    assert kw["tags"] == ["ml", "attention"] and len(kw["images"]) == 1 and kw["session_id"] == job.id
    staged = json.loads((store / "staged_queue.json").read_text())["pending"]
    assert [(s["source_note"], s["generated_by"], s["id"]) for s in staged] == [
        ("knowledge/ml/rope.md", "plugin", job.card_ids[0])]
    assert card_store.compute_diff("knowledge/ml/rope.md", NOTE) == ""
    # second run: nothing new
    with patch("app.agents.orchestrator.run_pipeline", new=AsyncMock(side_effect=fake_cards)), \
         patch("mlflow.set_experiment"):
        again = await run_job(jobs.JobRequest(paths=["knowledge/ml/rope.md"]), tmp_path)
    assert again.notes[0].status == "skipped" and again.total_cards == 0


@pytest.mark.anyio
async def test_generate_job_waits_for_synced_content(vault, tmp_path):
    root, _ = vault
    newer = NOTE + "\nmore\n"
    async def deliver():
        await asyncio.sleep(0.2)
        (root / "knowledge/ml/rope.md").write_text(newer)
    with patch("app.agents.orchestrator.run_pipeline", new=AsyncMock(side_effect=fake_cards)) as rp, \
         patch("mlflow.set_experiment"):
        task = asyncio.create_task(deliver())
        job = await run_job(jobs.JobRequest(paths=["knowledge/ml/rope.md"],
                                            expect={"knowledge/ml/rope.md": notes.sha256(newer)}), tmp_path)
        await task
    assert job.notes[0].status == "done"
    assert "more" in rp.call_args.kwargs["diff_content"]


@pytest.mark.anyio
async def test_generate_job_matches_raw_bytes_of_crlf_note(vault, tmp_path):
    """The plugin hashes the file's raw bytes; a CRLF note must still match."""
    root, _ = vault
    raw = (NOTE + "\nwindows line\n").replace("\n", "\r\n").encode()
    (root / "knowledge/ml/rope.md").write_bytes(raw)
    with patch("app.agents.orchestrator.run_pipeline", new=AsyncMock(side_effect=fake_cards)) as rp, \
         patch("mlflow.set_experiment"):
        job = await run_job(jobs.JobRequest(paths=["knowledge/ml/rope.md"],
                                            expect={"knowledge/ml/rope.md": hashlib.sha256(raw).hexdigest()}), tmp_path)
    assert job.notes[0].status == "done"
    assert "\r" not in rp.call_args.kwargs["diff_content"]


@pytest.mark.anyio
async def test_generate_job_times_out_when_sync_never_arrives(vault, tmp_path):
    with patch("app.agents.orchestrator.run_pipeline", new=AsyncMock(side_effect=fake_cards)) as rp, \
         patch("mlflow.set_experiment"):
        job = await run_job(jobs.JobRequest(paths=["knowledge/ml/rope.md"],
                                            expect={"knowledge/ml/rope.md": "0" * 64}), tmp_path)
    assert job.notes[0].status == "failed" and "Syncthing" in job.notes[0].detail
    assert rp.call_count == 0


@pytest.mark.anyio
async def test_all_pending_job_and_failure_detail(vault, tmp_path):
    with patch("app.agents.orchestrator.run_pipeline", new=AsyncMock(side_effect=RuntimeError("provider down"))), \
         patch("app.jobs.RETRY_BASE_DELAY", 0), patch("mlflow.set_experiment"):
        job = await run_job(jobs.JobRequest(all_pending=True), tmp_path)
    assert [n.path for n in job.notes] == ["knowledge/ml/rope.md"]
    assert job.notes[0].status == "failed" and job.error == "provider down"


def test_job_request_validation(vault):
    with pytest.raises(ValueError):
        jobs.JobRequest()  # neither paths nor all_pending
    with pytest.raises(ValueError):
        jobs.JobRequest(paths=["../../etc/passwd.md"])


def test_restart_marks_running_jobs_failed(vault, tmp_path):
    path = tmp_path / "jobs.json"
    mgr = jobs.JobManager(path)
    job = jobs.Job(id="j1", kind="generate", source="web", params={}, status="running", created_at="2026-12-01T00:00:00Z",
                   notes=[jobs.NoteProgress("knowledge/a.md", "running")])
    mgr.jobs[job.id] = job
    mgr.save()
    again = jobs.JobManager(path)
    assert again.jobs["j1"].status == "failed" and again.jobs["j1"].notes[0].status == "cancelled"


# ── routes ────────────────────────────────────────────────────────────────────

def test_notes_and_jobs_routes(vault, client):
    r = client.get("/notes")
    assert r.status_code == 200 and r.json()["pending"] == 1
    assert client.post("/jobs", json={"paths": ["../x.md"]}).status_code == 422
    with patch("app.jobs.JobManager.start"):  # don't run it; just check the API shape
        r = client.post("/jobs", json={"paths": ["knowledge/ml/rope.md"], "source": "web"})
        assert r.status_code == 202
        jid = r.json()["id"]
        assert client.get(f"/jobs/{jid}").json()["status"] == "queued"
        assert client.post(f"/jobs/{jid}/cancel").json()["status"] == "cancelled"
        assert [j["id"] for j in client.get("/jobs").json()["jobs"]] == [jid]
    assert client.get("/jobs/nope").status_code == 404


# ── tutor tools read the shared deck ──────────────────────────────────────────

@pytest.mark.anyio
async def test_tutor_tools_use_deck_and_all_device_logs(vault):
    from app.agents import tutor
    _, store = vault
    (store / "flashcards.json").write_text(json.dumps({"cards": [
        {"id": "c1", "type": "qa", "question": "What is RoPE?", "answer": "rotary", "sourceNotePath": "knowledge/ml/rope.md",
         "createdAt": "2026-11-01T00:00:00Z"},
        {"id": "c2", "type": "qa", "question": "What is HNSW?", "answer": "graph", "sourceNotePath": "knowledge/db/hnsw.md",
         "createdAt": "2026-11-01T00:00:00Z"}]}))
    (store / "staged_queue.json").write_text(json.dumps({"version": 1, "pending": [
        {"id": "s1", "type": "qa", "question": "Staged Q", "answer": "x", "source_note": "knowledge/ml/rope.md"}]}))
    write_log(store, "phone", [ev("review", "c1", quality=0)[0], ev("accept", "s1", seq=2)[0]])
    write_log(store, "mac", [ev("review", "c1", ts="2026-12-02T10:00:00.000Z", device="mac", quality=1)[0]])
    weak = await tutor.get_weak_cards(None)
    assert [c["id"] for c in weak] == ["c1"] and weak[0]["lapses"] == 2
    fails = await tutor.get_recent_review_failures(None, days=100000)
    assert [f["id"] for f in fails] == ["c1", "c1"]
    assert [c["id"] for c in await tutor.find_cards(None, "staged")] == ["s1"]  # accepted on the phone
    topics = {t["topic"]: t for t in await tutor.list_topics(None)}
    assert {k: t["cards"] for k, t in topics.items()} == {"ml": 2, "db": 1}
    assert topics["ml"]["reviewed"] == 1 and 0 < topics["ml"]["retention"] < 1
    assert topics["db"]["retention"] is None  # never reviewed
    assert list(topics) == ["ml", "db"]  # weakest (reviewed) first
