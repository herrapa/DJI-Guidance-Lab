r"""Starts Guidance Lab.

    .venv\Scripts\python guidance_lab.py              # real Guidance over USB
    .venv\Scripts\python guidance_lab.py --sim        # simulator
    .venv\Scripts\python guidance_lab.py --lang sv    # Swedish UI (default: English or the saved choice)
"""
import sys

from guidance.gui import main

if __name__ == "__main__":
    sys.exit(main())
