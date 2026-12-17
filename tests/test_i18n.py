"""Checks that every translatable string has a translation, with the same {placeholders}.

    .venv\\Scripts\\python -m unittest discover -s tests -v
"""
import string
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from guidance import i18n  # noqa: E402

SOURCES = sorted((ROOT / "guidance").rglob("*.py"))


def placeholders(text: str) -> set[str]:
    return {field for _, field, _, _ in string.Formatter().parse(text) if field}


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.messages = i18n.extract_messages(SOURCES)

    def test_messages_are_found(self):
        self.assertGreater(len(self.messages), 100)

    def test_every_language_is_complete(self):
        for lang in i18n.LANGUAGES:
            if lang == i18n.DEFAULT_LANGUAGE:
                continue
            catalog = i18n.load_catalog(lang)
            missing = sorted(m for m in self.messages if m not in catalog)
            self.assertEqual(missing, [], f"{lang}: missing translations (run tools/i18n_messages.py --missing {lang})")
            unused = sorted(m for m in catalog if m not in self.messages)
            self.assertEqual(unused, [], f"{lang}: translations for strings that no longer exist")

    def test_placeholders_match(self):
        for lang in i18n.LANGUAGES:
            for source, translated in i18n.load_catalog(lang).items():
                self.assertEqual(placeholders(source), placeholders(translated), f"{lang}: {source!r}")


class TranslateTest(unittest.TestCase):
    def tearDown(self):
        i18n.set_language(i18n.DEFAULT_LANGUAGE)

    def test_switching_language(self):
        i18n.set_language("sv")
        self.assertEqual(i18n.tr("Connect"), "Anslut")
        self.assertEqual(i18n.tr("{count} points", count=5), "5 punkter")
        i18n.set_language("en")
        self.assertEqual(i18n.tr("Connect"), "Connect")

    def test_unknown_language_and_message_fall_back_to_english(self):
        self.assertEqual(i18n.set_language("xx"), "en")
        i18n.set_language("sv")
        self.assertEqual(i18n.tr("Not in any catalog {n}", n=1), "Not in any catalog 1")


if __name__ == "__main__":
    unittest.main()
