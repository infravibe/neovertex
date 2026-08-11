import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from governance.config import Settings
from governance.entry_point import GovernanceLayer

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def test_settings(tmp_path):
    return Settings(
        db_path=str(tmp_path / "test_governance.db"),
        entitlement_matrix_path=str(REPO_ROOT / "data" / "entitlement_matrix.json"),
        corpus_dir=str(REPO_ROOT / "data" / "kestrel_corpus"),
        seed_entities_path=str(REPO_ROOT / "data" / "seed_entities.json"),
        use_mock_llm=True,
    )


@pytest.fixture()
def layer(test_settings):
    return GovernanceLayer(test_settings)
