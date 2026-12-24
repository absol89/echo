from pathlib import Path

from freefall.live import files, pyrun


def test_a_read_file_is_named_with_its_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(pyrun, "_box", lambda job, s: {"texts": [Path(f).read_text() for f in job["files"]]})
    monkeypatch.setattr(files, "matches", lambda a: [])
    monkeypatch.setattr(files, "resolve", lambda a: Path(a))
    old, new = tmp_path / "old", tmp_path / "from Rosa"
    for d in (old, new):
        d.mkdir()
        (d / "Club budget.csv").write_text(d.name)
    one = pyrun.read([str(new / "Club budget.csv")])
    assert "from Rosa\\Club budget.csv\nfrom Rosa" in one
    both = pyrun.read([str(d / "Club budget.csv") for d in (old, new)])
    assert "old\\Club budget.csv\nold" in both and "from Rosa\\Club budget.csv\nfrom Rosa" in both
    many = [old / f"{i}.txt" for i in range(5)]
    for p in many:
        p.write_text("x")
    assert pyrun.read([str(p) for p in many]).startswith("--- 0.txt\nx")
