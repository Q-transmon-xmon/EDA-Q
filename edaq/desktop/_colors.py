"""Light and dark equivalents for widget surfaces, CAD inks and process layers."""

import re

from PySide6.QtGui import QColor, QPalette

theme = "dark"
_LIGHT = {
    source: "#" + color
    for color, group in {
        "ffffff": "0a111b 101a25 111923 151e2b 171d27 212b39 0e1621",
        "f5f8fb": "101721 111722 111822 131b26 1b222d 111d2a",
        "edf2f7": "141e2b 1d2531 1d2632 1d2935 273240 182839",
        "deeaf4": "253344 263849 2b3849",
        "cbeee8": "103333 183d40 1a2d38 204242 205454 205650 214645 27514e",
        "e1f4f1": "1b333a 25484c",
        "b8e4de": "295256 2e605f 1d5657",
        "9bcac6": "275156 295354 346460",
        "d6e0e9": "1c3142 222b37 283545 29384b 2b3645 2b3948 2c3745 303946 303a47 304055 374457",
        "b6c6d5": "334859 344152 34455a 394556 495364 506275",
        "94a8bb": "3b495b 546579 57728b 66798e",
        "63788d": "4b6278 58677c 718093 7c90a7",
        "364e67": "697487 85adb8 90a2b8 94a8c1 98aabd 99b5c9 9bafc4 9eb2c6 a5bbca a6b6c9 c9daef",
        "152c40": "c9d6e4 cfdae8 cfe5ef d7edf5 dae4ef dce5f0 e2ebf6",
        "064b49": "71e5d6 75f2dd 80e4d7 dafff9 effffe",
        "006f69": "47cfb5 54dece 56e3c7 62d5ce 68c9a1",
        "008a7c": "4cc8b8 4eabac 51daca 75e2cc",
        "6742b8": "ae93ff bc9afa",
        "8a319e": "db99f3",
        "105aa5": "509cff 61a8f5 80b7ff",
        "146887": "64c9eb a6d9ed",
        "4f688e": "7587ac",
        "b02455": "ce86b2 ec799c f286ac",
        "a52d1e": "e67e85 ff694f ff9276 ff9279 ff9384 ff957c ff9683 ff9776 ff987e ffd3bd",
        "ffede9": "532f32",
        "a24500": "f5b85e ffca62 f9c679 f4cd75 ffae6b ffbf69 ffd886 ffdc85 ffe095 ffe296 ffe49b",
        "c1490d": "fff4cd",
        "ffedcd": "394033 53402a",
        "faffff": "0a2428 122f32",
        "e5edf4fc": "e5182839",
    }.items()
    for source in group.split()
}


def color(value):
    if theme == "light" and isinstance(value, str) and value.startswith("#"):
        return _LIGHT.get(value[1:], value)
    return value


def ink(value):
    return QColor(color(value))


def stylesheet(css):
    if theme == "dark":
        return css
    css = css.replace("color:white", "color:#152c40")
    return re.sub("#[0-9a-f]{6}([0-9a-f]{2})?", lambda m: color(m[0]), css)


def style_widget(widget, css):
    widget._theme_css = css
    widget.setStyleSheet(stylesheet(css))


def apply_palette(app):
    from ._theme import DIM, STYLE, TEXT

    pal = app.style().standardPalette()
    role = QPalette.ColorRole
    for key, value in {
        role.Window: "#171d27",
        role.WindowText: TEXT,
        role.Text: TEXT,
        role.Base: "#171d27",
        role.Highlight: "#205454",
        role.HighlightedText: TEXT,
        role.Button: "#1d2531",
        role.ButtonText: TEXT,
        role.PlaceholderText: DIM,
        role.ToolTipText: TEXT,
        role.ToolTipBase: "#212b39",
    }.items():
        pal.setColor(key, ink(value))
    app.setPalette(pal)
    app.setStyleSheet(stylesheet(STYLE))
