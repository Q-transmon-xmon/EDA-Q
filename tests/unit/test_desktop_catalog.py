"""Keep the native UI bilingual without making Qt mandatory for unit tests."""

import ast
import copy
import re
from pathlib import Path

from edaq.desktop import _i18n
from edaq.desktop._translations import EN


def test_translations_cover_authored_phrases():
    missing = set()
    for file in Path(_i18n.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf8"))):
            if not isinstance(node, ast.Call) or getattr(node.func, "id", None) != "tr":
                continue
            source = getattr(node.args[0], "value", None)
            if isinstance(source, str) and re.search("[一-龥]", source) and source not in EN:
                missing.add(source)
    assert not missing
    for source, english in EN.items():
        assert english and source.count("{}") == english.count("{}"), source


def test_live_labels_and_deep_copy(monkeypatch):
    monkeypatch.setattr(_i18n, "language", "zh")
    phrase = _i18n.tr("已保存   ·   ") + "量子比特.json"
    copied = copy.deepcopy(phrase)
    monkeypatch.setattr(_i18n, "language", "en")
    assert _i18n.display(copied) == "Saved   ·   量子比特.json"
    assert _i18n.display(phrase[:5]) == "Saved"
    assert _i18n.display("量子比特") == "量子比特"
    monkeypatch.setattr(_i18n, "keys", {"F5": "F10", "Ctrl+S": "Ctrl+Alt+S"})
    assert _i18n.display(_i18n.tr("生成并验证   F5")).endswith("F10")
    assert _i18n.display(_i18n.tr("保存   Ctrl+S")).endswith("Ctrl+Alt+S")
