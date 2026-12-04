"""
flaskbb.cli.bootstrap
~~~~~~~~~~~~~~~~~~~~~

Prepares the database before FlaskBB starts, e.g. in a container entrypoint.

:copyright: (c) 2026 by the FlaskBB Team.
:license: BSD, see LICENSE for more details.
"""

import time
from random import uniform

import click
import sqlalchemy as sa
from flask.cli import with_appcontext
from sqlalchemy.exc import OperationalError

from flaskbb.cli.main import flaskbb
from flaskbb.cli.utils import FlaskBBCLIError, run_flaskbb
from flaskbb.extensions import db
from flaskbb.user.models import User

INSTALL_HINT = """\
The database is empty and no administrator credentials were provided.
Pass --username, --email and --password (or set ADMIN_USERNAME, ADMIN_EMAIL
and ADMIN_PASSWORD), or install FlaskBB interactively with 'flaskbb install'."""


@flaskbb.command()
@click.option("--wait-only", is_flag=True, help="Only wait for the database.")
@click.option(
    "--timeout",
    default=60,
    show_default=True,
    envvar="FLASKBB_DB_TIMEOUT",
    help="Seconds to wait for the database.",
)
@click.option("--username", envvar="ADMIN_USERNAME", help="The administrator created on install.")
@click.option("--email", envvar="ADMIN_EMAIL", help="The administrator's email address.")
@click.option("--password", envvar="ADMIN_PASSWORD", help="The administrator's password.")
@click.option(
    "--enable-plugins",
    default="",
    help="Comma separated plugins to enable and install after a fresh installation, or 'all'.",
)
@with_appcontext
def bootstrap(
    wait_only: bool,
    timeout: int,
    username: str | None,
    email: str | None,
    password: str | None,
    enable_plugins: str,
):
    """Waits for the database and then installs FlaskBB into an empty
    database or migrates an existing one. Plugins can be seeded during a
    fresh installation. Safe to run before every start of FlaskBB.
    """
    wait_for_database(timeout)
    if wait_only:
        return

    installed = is_installed()
    if installed:
        # also applies the new migrations of every enabled plugin
        run_flaskbb("Migrating the database", "db", "upgrade")
    elif username and email and password:
        plugins = ["--enable-plugins", enable_plugins] if enable_plugins else []
        run_flaskbb(
            "The database is empty, installing FlaskBB",
            "install",
            "--force",
            "--username",
            username,
            "--email",
            email,
            "--password",
            password,
            *plugins,
        )
    else:
        raise FlaskBBCLIError(INSTALL_HINT, fg="red")


def wait_for_database(timeout: int):
    deadline = time.monotonic() + timeout
    while True:
        try:
            with db.engine.connect():
                return
        except OperationalError as exc:
            tm = time.monotonic()  # attempt timestamp
            if tm >= deadline:
                raise FlaskBBCLIError(
                    f"The database isn't reachable after {timeout}s: {exc}", fg="red"
                ) from exc
            click.secho("[+] Waiting for the database...", fg="cyan")
            jitter = uniform(0, 0.05)
            wtime = min(2 + jitter, deadline - tm)
            time.sleep(wtime)


def is_installed() -> bool:
    # an install that failed halfway leaves the tables behind, but no user
    if not sa.inspect(db.engine).has_table(User.__tablename__):
        return False
    with db.engine.connect() as connection:
        return connection.scalar(sa.select(User.id).limit(1)) is not None
