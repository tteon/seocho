"""Optional PostgreSQL registry for trusted operators' RDF bundle identities."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from ._agent_validation import Snapshot

if TYPE_CHECKING:
    from psycopg import Connection


class OntologyVersionRegistry:
    """Bind each workspace, package and version to one verified bundle.

    The caller owns the psycopg connection and authorizes workspace access.
    Registration records metadata only. It makes no validation or approval decision.
    """

    def __init__(self, connection: Connection[Any], *, workspace_id: str) -> None:
        if (
            not isinstance(workspace_id, str)
            or not workspace_id
            or workspace_id != workspace_id.strip()
            or not workspace_id.isprintable()
            or len(workspace_id) > 256
        ):
            raise ValueError(
                "Choose a nonblank workspace without surrounding whitespace."
            )
        self._connection = connection
        self._workspace = workspace_id

    def install(self) -> None:
        """Install once in a dedicated operator database before granting access."""
        with self._connection.transaction():
            self._connection.execute("CREATE SCHEMA IF NOT EXISTS seocho")
            self._connection.execute("""
                CREATE TABLE IF NOT EXISTS seocho.ontology_versions (
                    workspace_id text NOT NULL,
                    package_id text NOT NULL,
                    version text NOT NULL,
                    bundle_sha256 text NOT NULL CHECK (bundle_sha256 ~ '^[0-9a-f]{64}$'),
                    turtle_sha256 text NOT NULL CHECK (turtle_sha256 ~ '^[0-9a-f]{64}$'),
                    PRIMARY KEY (workspace_id, package_id, version)
                )
            """)

    def register(self, bundle: str | Path) -> dict[str, str]:
        """Register a verified local bundle, refusing to replace an existing pin."""
        identity = Snapshot.read(Path(bundle)).identity()
        with self._connection.transaction():
            result = self._connection.execute(
                """
                INSERT INTO seocho.ontology_versions
                    (workspace_id, package_id, version, bundle_sha256, turtle_sha256)
                VALUES (%(workspace_id)s, %(package_id)s, %(version)s,
                        %(bundle_sha256)s, %(turtle_sha256)s)
                ON CONFLICT (workspace_id, package_id, version) DO NOTHING
                """,
                {"workspace_id": self._workspace, **identity},
            )
            # At READ COMMITTED a separate statement sees a concurrent winner
            # after the unique index has made our INSERT wait for its commit.
            if result.rowcount == 0:
                current = self._lookup(identity["package_id"], identity["version"])
                if current != identity:
                    raise ValueError("Version already names a different bundle.")
        return identity

    def resolve(self, package_id: str, version: str) -> dict[str, str] | None:
        """Read the exact workspace pin or return None if unregistered."""
        with self._connection.transaction():
            return self._lookup(package_id, version)

    def _lookup(self, package_id: str, version: str) -> dict[str, str] | None:
        from psycopg.rows import dict_row

        with self._connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT package_id, version, bundle_sha256, turtle_sha256
                FROM seocho.ontology_versions
                WHERE workspace_id = %s AND package_id = %s AND version = %s
                """,
                (self._workspace, package_id, version),
            )
            return cursor.fetchone()
