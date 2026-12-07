"""Create the database tables for a fresh database, then list them.

    cd backend
    DATABASE_URL='postgresql://...' python -m scripts.init_db

Safe to run more than once: existing tables and data are left alone.
The app also does this on startup, so running it is optional.
"""
from sqlalchemy import inspect

from app import models  # noqa: F401  (registers the tables)
from app.db import Base, engine


def main() -> None:
    Base.metadata.create_all(engine)
    tables = sorted(inspect(engine).get_table_names())
    print(f"{engine.url.render_as_string(hide_password=True)}: {', '.join(tables)}")


if __name__ == "__main__":
    main()
