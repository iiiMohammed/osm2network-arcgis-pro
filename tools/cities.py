"""Read benchmarks/cities.csv for the Benchmark workflow.

  python tools/cities.py names              JSON list of city names
  python tools/cities.py sources            "city source bbox" lines
  python tools/cities.py settings <city>    profile=, pairs=, bands= lines for $GITHUB_OUTPUT
"""
import csv
import json
import os
import sys

CITIES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "benchmarks", "cities.csv")


def rows():
    with open(CITIES, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main(argv):
    cmd = argv[0] if argv else ""
    if cmd == "names":
        print(json.dumps([r["city"] for r in rows()]))
    elif cmd == "sources":
        for r in rows():
            print(r["city"], r["source"], r["bbox"].replace(" ", ""))
    elif cmd == "settings" and len(argv) == 2:
        r = next(r for r in rows() if r["city"] == argv[1])
        print("profile=" + r["profile"])
        print("pairs=" + r["pairs"])
        print("bands=" + r["bands"])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
