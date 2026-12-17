from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


def test_alembic_revisions_fit_configured_version_column_and_have_single_head() -> None:
    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / "alembic.ini"))
    scripts = ScriptDirectory.from_config(cfg)
    assert len(scripts.get_heads()) == 1
    for rev in scripts.walk_revisions():
        assert len(rev.revision) <= 128
