from types import SimpleNamespace

import pytest

from ereader_digest.phase2b_control import ControlError, run_control_selection


def test_control_gate_rejects_changed_story_count_before_selection():
    preparation = SimpleNamespace(stories=())
    with pytest.raises(ControlError, match="expected 51 control Stories"):
        run_control_selection(preparation, None)
