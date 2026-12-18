"""The autopilot's DS mode wrappers must produce Thumb code and restore surrounding ARM code."""

import pytest

from decompnet.forks import drafts


def test_missing_disassembly_leaves_a_candidate_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(drafts, "_dsd_block", lambda *a: None)
    source = "void probe(void) {}"
    assert drafts.ds_mode_source(tmp_path, "unit", "probe", source) == source


@pytest.mark.parametrize(("thumb", "mode"), [(True, "on"), (False, "off")])
def test_ds_mode_is_limited_to_one_function(tmp_path, monkeypatch, thumb, mode):
    monkeypatch.setattr(drafts, "_dsd_block", lambda *a: ("", thumb))
    src = drafts.ds_mode_source(tmp_path, "u", "f", "void f(void) {}")
    assert src.splitlines() == ["#pragma push", f"#pragma thumb {mode}", "void f(void) {}", "#pragma pop"]
