from pathlib import Path

from src import rebrand


def env(tmp_path: Path) -> dict[str, str]:
    return {"HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path / "data"),
            "XDG_CACHE_HOME": str(tmp_path / "cache"), "XDG_STATE_HOME": str(tmp_path / "state")}


def test_moves_old_folders_and_renames_prefixed_files(tmp_path: Path) -> None:
    old = tmp_path / "data/xcinemalab"
    old.mkdir(parents=True)
    (old / "xcinemalab.sqlite3").write_text("db")
    (old / "xcinemalab-backup.sqlite3").write_text("backup")
    (old / "startup.json").write_text("{}")
    (tmp_path / "cache/xcinemalab/images").mkdir(parents=True)
    moved = rebrand.migrate(env(tmp_path))
    new = tmp_path / "data/xflowlab"
    assert moved == [new, tmp_path / "cache/xflowlab"]
    assert not old.exists()
    assert (new / "xflowlab.sqlite3").read_text() == "db"
    assert (new / "xflowlab-backup.sqlite3").read_text() == "backup"
    assert (new / "startup.json").exists()
    assert (tmp_path / "cache/xflowlab/images").is_dir()


def test_never_overwrites_existing_new_data(tmp_path: Path) -> None:
    (tmp_path / "data/xcinemalab").mkdir(parents=True)
    (tmp_path / "data/xflowlab").mkdir(parents=True)
    (tmp_path / "data/xflowlab/xflowlab.sqlite3").write_text("new")
    assert rebrand.migrate(env(tmp_path)) == []
    assert (tmp_path / "data/xcinemalab").is_dir()
    assert (tmp_path / "data/xflowlab/xflowlab.sqlite3").read_text() == "new"


def test_nothing_to_do(tmp_path: Path) -> None:
    assert rebrand.migrate(env(tmp_path)) == []
