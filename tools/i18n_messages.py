r"""Lists translatable messages, e.g. to add a language or find missing translations.

    .venv\Scripts\python tools\i18n_messages.py              # all messages
    .venv\Scripts\python tools\i18n_messages.py --missing sv # messages without a Swedish translation
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # so the guidance package is found

from guidance.i18n import extract_messages, load_catalog  # noqa: E402


def source_files():
    return sorted((ROOT / "guidance").rglob("*.py"))


def main(argv) -> int:
    messages = extract_messages(source_files())
    if "--missing" in argv:
        catalog = load_catalog(argv[argv.index("--missing") + 1])
        messages = {m: where for m, where in messages.items() if m not in catalog}
    for message, where in sorted(messages.items()):
        print(f"{message!r}  # {where[0]}")
    print(f"\n{len(messages)} messages", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
