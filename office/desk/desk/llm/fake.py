"""``python -m desk.llm.fake --port 8099``: run the fake model gateway (see fake_gateway.py, README.md)."""

import sys

from desk.llm.fake_gateway import main

if __name__ == "__main__":
    sys.exit(main())
