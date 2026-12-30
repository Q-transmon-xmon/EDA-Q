"""Bilingual UI text. Project data and solver evidence are never translated in place."""

import os
from collections.abc import Mapping

from ._translations import EN

language = os.getenv("EDAQ_WORKER_LANGUAGE", "zh")
keys: dict[str, str] = {}


def _variant(value, lang):
    return value.forms[lang] if isinstance(value, Phrase) else str(value)


class Phrase(str):
    """Carry both renderings until Qt takes its own copy of the string."""

    forms: dict[str, str]

    def __new__(cls, zh, en):
        result = super().__new__(cls, en if language == "en" else zh)
        result.forms = {"zh": zh, "en": en}
        return result

    def __getitem__(self, key):
        if isinstance(key, slice):
            return Phrase(self.forms["zh"][key], self.forms["en"][key])
        return super().__getitem__(key)

    def __getnewargs__(self):
        return self.forms["zh"], self.forms["en"]

    def __add__(self, other):
        return Phrase(*(self.forms[k] + _variant(other, k) for k in ("zh", "en")))

    def __radd__(self, other):
        return Phrase(*(_variant(other, k) + self.forms[k] for k in ("zh", "en")))


def tr(source, *args):
    if isinstance(source, Phrase):
        return Phrase(source.forms["zh"], source.forms["en"])
    en = EN.get(source, source)
    if args:
        return Phrase(
            source.format(*(_variant(v, "zh") for v in args)),
            en.format(*(_variant(v, "en") for v in args)),
        )
    return Phrase(source, en)


class _Labels(Mapping):
    def __init__(self, values):
        self._values = values

    def __getitem__(self, key):
        value = self._values[key]
        if isinstance(value, tuple):
            return (tr(value[0]), *value[1:])
        return tr(value)

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)


def local_labels(values):
    return _Labels(values)


def display(value):
    text = _variant(value, language)
    if keys and isinstance(value, Phrase):
        import re

        # Only action shortcuts can be rebound. Leave CAD units and single keys intact.
        text = re.sub(
            r"(?<![A-Za-z0-9+])(?:Ctrl\+Shift\+S|Ctrl\+[A-Z]|Shift\+F5|F(?:11|[1-9]))(?![a-zA-Z0-9])",
            lambda m: keys.get(m[0], m[0]),
            text,
        )
    return text


def bind(obj, setter, value):
    """Only bind authored UI phrases. Never reinterpret arbitrary user strings."""
    if isinstance(value, Phrase):
        if not hasattr(obj, "_phrases"):
            obj._phrases = {}
        obj._phrases[setter] = value
        value = display(value)
    elif hasattr(obj, "_phrases"):
        obj._phrases.pop(setter, None)
    getattr(obj, setter)(value)


def add_option(box, value, data):
    if not hasattr(box, "_options"):
        box._options = {}
    box._options[box.count()] = value
    box.addItem(display(value), data)


def menu(bar, title):
    m = bar.addMenu(display(title))
    bind(m, "setTitle", title)
    return m


def retranslate(root):
    from PySide6.QtCore import QObject, QSignalBlocker
    from PySide6.QtWidgets import QTableWidget

    for widget in [root, *root.findChildren(QObject)]:
        for setter, value in getattr(widget, "_phrases", {}).items():
            getattr(widget, setter)(display(value))
        if hasattr(widget, "_options"):
            with QSignalBlocker(widget):
                for index, value in widget._options.items():
                    widget.setItemText(index, display(value))
        if isinstance(widget, QTableWidget) and hasattr(widget, "_headings"):
            widget.setHorizontalHeaderLabels([display(v) for v in widget._headings])
            for i in range(widget.rowCount()):
                for j in range(widget.columnCount()):
                    item = widget.item(i, j)
                    if item and hasattr(item, "_source") and hasattr(item, "_ink"):
                        from ._colors import ink

                        item.setForeground(ink(item._ink))
                        item.setText(display(item._source))
                        item.setToolTip(item.text())
