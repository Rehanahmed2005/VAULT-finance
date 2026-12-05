"""Initialize a fresh ledger using the DATABASE_URL in the supplied environment file."""

import argparse
import os
import sys
from pathlib import Path

from dotenv import dotenv_values

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("env_file", type=Path)
    args = parser.parse_args()
    database_url = dotenv_values(args.env_file).get("DATABASE_URL")
    if not database_url:
        parser.error("The selected file must define DATABASE_URL.")
    os.environ["DATABASE_URL"] = database_url
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from Database import init_db

    try:
        init_db(migrate_empty_legacy=True)
    except ValueError as error:
        sys.exit(str(error))
    print("Multi-user ledger schema initialized.")
