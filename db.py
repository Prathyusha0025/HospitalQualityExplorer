# Database connection for Hospital Quality Explorer
# RealDictCursor allows database rows to be accessed by column name.
#
# Supports two sets of environment variable names, since the two of us
# set this up independently on different machines:
#   - HOSPITAL_DB_HOST / HOSPITAL_DB_PORT / HOSPITAL_DB_NAME / etc.
#   - DB_HOST / DB_PORT / DB_NAME / etc.
# Either naming works - HOSPITAL_DB_* is checked first, then DB_* as a
# fallback, so nobody has to change their existing setup.

import os
import re
import subprocess
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

# Loads a .env file if one exists in the project folder. Does nothing
# (no error) if there isn't one, so this is safe either way.
load_dotenv()


def _setting(primary_name, fallback_name, default):
    return os.environ.get(primary_name) or os.environ.get(fallback_name) or default


def _default_host():
    """On plain Linux or macOS, 'localhost' is correct. Inside WSL,
    'localhost' refers to WSL's own network, not Windows' - so if no
    host is set explicitly, this detects WSL2's default gateway (the
    address that reaches services running on Windows) instead."""
    try:
        result = subprocess.run(
            ["ip", "route", "show", "default"],
            capture_output=True, text=True, timeout=3
        )
        match = re.search(r'default via (\d+\.\d+\.\d+\.\d+)', result.stdout)
        if match and "microsoft" in open("/proc/version").read().lower():
            return match.group(1)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass
    return "localhost"


DB_CONFIG = {
    "host": _setting("HOSPITAL_DB_HOST", "DB_HOST", None) or _default_host(),
    "port": _setting("HOSPITAL_DB_PORT", "DB_PORT", "5432"),
    "dbname": _setting("HOSPITAL_DB_NAME", "DB_NAME", "postgres"),
    "user": _setting("HOSPITAL_DB_USER", "DB_USER", "postgres"),
    "password": _setting("HOSPITAL_DB_PASSWORD", "DB_PASSWORD", ""),
}


def get_connection():
    """Open a new connection to the database.

    Raises a clear, readable error instead of letting a raw psycopg2
    exception with a cryptic message reach the user.
    """
    try:
        return psycopg2.connect(**DB_CONFIG, cursor_factory=RealDictCursor)
    except psycopg2.OperationalError as e:
        raise ConnectionError(
            "Could not connect to the database. Check that PostgreSQL is "
            f"running and your connection settings are correct.\n"
            f"Tried host: {DB_CONFIG['host']}\nDetails: {e}"
        )


# Test the database connection without changing any records.
if __name__ == "__main__":
    try:
        with get_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) AS total FROM hospital_3nf.hospital")
                result = cursor.fetchone()
                print("Database connected successfully!")
                print(f"Total hospitals: {result['total']}")
    except (psycopg2.Error, ConnectionError) as error:
        print("Database connection failed!")
        print(error)