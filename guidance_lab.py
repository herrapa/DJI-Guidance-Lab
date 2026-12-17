r"""Startar Guidance Lab.

    .venv\Scripts\python guidance_lab.py          # riktig Guidance via USB
    .venv\Scripts\python guidance_lab.py --sim    # simulatorn
"""
import sys

from guidance.gui import main

if __name__ == "__main__":
    sys.exit(main())
