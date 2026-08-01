"""Test configuration: make the repo importable and provide helpers."""
import sys
from dataclasses import replace
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ases.config import Settings, settings as default_settings  # noqa: E402


@pytest.fixture()
def tmp_settings(tmp_path) -> Settings:
    """Isolated settings so runs write under a temp dir, auto-approve on."""
    return replace(
        default_settings,
        runs_root=tmp_path / "runs",
        workspace_root=tmp_path / "workspace",
        auto_approve=True,
        retry_base_delay_s=0.0,
    )
