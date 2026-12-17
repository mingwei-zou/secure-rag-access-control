"""Run with python demo.py, optionally followed by --audit."""
from argparse import ArgumentParser
from contextlib import closing
from lab import ROOT, database, search, utc


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--audit", action="store_true", help="show the separate analyst view")
    args = parser.parse_args()
    query = "orion outage update"
    print(f'Actor alex | Query "{query}" | 2027-01-15 UTC | top 2')
    with closing(database()) as db:
        for clock in ("08:59:59", "09:00:00", "09:59:59", "10:00:00"):
            response = search(db, "alex", utc(clock), query)
            print(f'\n{clock}  request #{response["request_id"]}')
            for hit in response["results"]:
                print(f'  [{hit["citation"]}] {hit["title"]}  |  {hit["excerpt"]}')
        if args.audit:
            print("\nAnalyst view")
            rows = db.execute((ROOT / "audit.sql").read_text(encoding="utf-8"))
            print(" | ".join(col[0] for col in rows.description))
            for row in rows:
                print(" | ".join(str(x) for x in row))


if __name__ == "__main__":
    main()
