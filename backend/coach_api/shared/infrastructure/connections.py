"""Where the external databases are: reads backend/.env once and builds the Aptem and KBC attendance connection strings."""

from pathlib import Path
from psycopg.conninfo import conninfo_to_dict
from psycopg.conninfo import make_conninfo
import os


DEFAULT_ATTENDANCE_DATABASE = "AiTeamKBC"


ENV_FILE_NAME = ".env"


def load_env_file() -> None:
    if getattr(load_env_file, "_loaded", False):
        return

    # backend/.env: this file is backend/coach_api/shared/infrastructure/connections.py
    env_path = Path(__file__).resolve().parents[3] / ENV_FILE_NAME
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())

    load_env_file._loaded = True


def get_aptem_connection_string() -> str:
    load_env_file()
    return os.environ.get("APTEMAUTOEXTRACTINGDATABASE", "")


def get_kbc_attendance_connection_string() -> str:
    load_env_file()
    connection_string = os.environ.get("KBCDATABASE", "")
    if not connection_string:
        raise RuntimeError("KBCDATABASE is not configured.")

    database_name = os.environ.get("KBC_ATTENDANCE_DATABASE", DEFAULT_ATTENDANCE_DATABASE)
    try:
        conninfo = conninfo_to_dict(connection_string)
        conninfo["dbname"] = database_name
        return make_conninfo(**conninfo)
    except Exception as exc:
        raise RuntimeError(f"Unable to prepare KBC attendance database connection: {exc}") from exc
