"""``python -m desk.contractgen [--check]``: write or verify office/contracts."""

import sys

from desk.contractgen import drift, write


def main() -> int:
    if "--check" in sys.argv[1:]:
        stale = drift()
        if stale:
            print("contracts out of date: " + ", ".join(stale) + " (run: uv run python -m desk.contractgen)")
            return 1
        print("contracts up to date")
        return 0
    changed = write()
    print("wrote: " + (", ".join(changed) if changed else "nothing (already up to date)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
