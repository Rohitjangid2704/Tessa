import argparse
import os

import uvicorn

from tessa_demo.app import create_app
from tessa_demo.database import DatabaseMirror
from tessa_demo.dataset import MANAGER_TOKEN, STAFF_EMAIL, STAFF_PASSWORD

DEFAULT_PORT = 8504
DSN_VARIABLE = "FAKE_TARGET_DSN"


def tessa_environment() -> dict[str, str] | None:
    """The values Tessa needs to test this app, when the deployment says where it is."""
    public_url = os.environ.get("DEMO_PUBLIC_URL")
    truth_dsn = os.environ.get("DEMO_TRUTH_DSN")
    seed_dsn = os.environ.get(DSN_VARIABLE)
    if not (public_url and truth_dsn and seed_dsn):
        return None
    return {
        "FAKE_TARGET_URL": public_url,
        "STAFF_EMAIL": STAFF_EMAIL,
        "STAFF_PASSWORD": STAFF_PASSWORD,
        "MANAGER_TOKEN": MANAGER_TOKEN,
        "TRUTH_DB_DSN": truth_dsn,
        "SEED_DB_DSN": seed_dsn,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Tessa fake target")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--database",
        action="store_true",
        help=f"serve rooms and issues from the Postgres database named by ${DSN_VARIABLE}",
    )
    parser.add_argument(
        "--defect",
        action="append",
        default=[],
        help="switch a known defect on at start (repeatable); /qa/defects can still flip it",
    )
    arguments = parser.parse_args()
    database = DatabaseMirror(os.environ[DSN_VARIABLE]) if arguments.database else None
    app = create_app(
        database=database, defects=arguments.defect, tessa_environment=tessa_environment()
    )
    uvicorn.run(app, host=arguments.host, port=arguments.port, log_level="info")


if __name__ == "__main__":
    main()
