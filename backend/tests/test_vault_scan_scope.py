from app.tools.vault_scan import MIN_WORDS, iter_notes, note_eligibility

BODY = " ".join(["word"] * MIN_WORDS)


def test_learning_note_is_eligible():
    assert note_eligibility(f"---\ntype: paper\n---\n{BODY}") is None
    assert note_eligibility(BODY) is None  # no frontmatter is fine


def test_skip_types_and_stubs():
    assert note_eligibility(f"---\ntype: index\n---\n{BODY}") == "type: index"
    assert note_eligibility(f"---\ntype: task   # comment\n---\n{BODY}") == "type: task"
    assert note_eligibility("---\ntype: note\n---\nshort stub").startswith("under")


def test_career_folder_excluded(tmp_path):
    for rel in ["knowledge/ml/a.md", "knowledge/career/b.md", "knowledge/ml/_index.md"]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(BODY)
    assert [r for r, _ in iter_notes(tmp_path, ["knowledge"])] == ["knowledge/ml/a.md"]
