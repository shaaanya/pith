import importlib.util
from pathlib import Path

_p = Path(__file__).resolve().parents[1] / "eval" / "content" / "check_saved_reels.py"
_spec = importlib.util.spec_from_file_location("check_saved_reels", _p)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


def test_script_mismatch_flags_cyrillic_caption_with_latin_transcript():
    assert mod.script_mismatch("Привет как дела друзья", "pre vet cow ah dela") is True


def test_script_mismatch_false_for_same_script():
    assert mod.script_mismatch("Hello friends", "hello there friends") is False
    assert mod.script_mismatch("Привет друзья", "привет всем друзья") is False


def test_script_mismatch_false_when_either_empty():
    assert mod.script_mismatch("", "hello") is False
    assert mod.script_mismatch("Привет", "") is False
