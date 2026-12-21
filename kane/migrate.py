"""`python -m kane.migrate` applies pending database migrations. The server runs it before each start."""
from .db import run_migrations
from .export import rekey_deletions

if __name__ == "__main__":
    applied = run_migrations()
    print("migrations applied:", ", ".join(applied) if applied else "none (up to date)")
    converted = rekey_deletions()
    if converted:
        print(f"delete records converted from a plain hash to a keyed tag: {converted}")
