"""Minimal localization.

Source strings are English and double as message ids (gettext style)::

    from guidance.i18n import tr, N_
    label.setText(tr("Connected: {source}", source=name))

- ``tr(text, **fields)`` translates now and fills ``{placeholders}``.
- ``N_(text)`` only marks a module-level constant for translation; translate it
  with ``tr()`` where it is displayed (the language may be chosen after import).

Catalogs live in ``guidance/locale/<lang>.py`` as a dict ``MESSAGES``.
A missing translation falls back to English. ``tests/test_i18n.py`` checks
that every marked string has a translation in every catalog.
"""
from __future__ import annotations

import importlib

DEFAULT_LANGUAGE = "en"
LANGUAGES = {"en": "English", "sv": "Svenska"}  # language names are shown in their own language

_language = DEFAULT_LANGUAGE
_catalog: dict[str, str] = {}


def N_(text: str) -> str:
    """Marks a string for translation without translating it (for constants)."""
    return text


def tr(text: str, **fields) -> str:
    """Translates ``text`` to the current language and formats ``{placeholders}``."""
    translated = _catalog.get(text, text)
    return translated.format(**fields) if fields else translated


def load_catalog(language: str) -> dict[str, str]:
    if language == DEFAULT_LANGUAGE:
        return {}
    return dict(importlib.import_module(f"guidance.locale.{language}").MESSAGES)


def set_language(language: str) -> str:
    """Selects the UI language. Unknown languages fall back to English. Returns the language used."""
    global _language, _catalog
    if language not in LANGUAGES:
        language = DEFAULT_LANGUAGE
    _catalog = load_catalog(language)
    _language = language
    return language


def current_language() -> str:
    return _language


def extract_messages(paths) -> dict[str, list[str]]:
    """Finds every string literal passed to tr() or N_() in the given .py files.

    Returns {message: ["file:line", ...]}. Used by tests/test_i18n.py and
    tools/i18n_messages.py; not needed at runtime.
    """
    import ast
    from pathlib import Path

    found: dict[str, list[str]] = {}
    for path in paths:
        path = Path(path)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("tr", "N_")
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                found.setdefault(node.args[0].value, []).append(f"{path.as_posix()}:{node.lineno}")
    return found
