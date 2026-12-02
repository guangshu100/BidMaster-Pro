"""Set BIDMASTER_TEST_PG_DSN to a test database to also exercise the PostgreSQL bootstrap script."""

import os
import unittest
from pathlib import Path
from uuid import uuid4

import asyncpg
from sqlalchemy.dialects import mysql, postgresql
from sqlalchemy.schema import CreateTable

from services.models import Base


class TestLongTextTypes(unittest.TestCase):
    def test_table_ddl_preserves_long_text_on_both_backends(self):
        columns = {
            "documents": "parsed_content",
            "chapters": "content",
            "crawl_results": "content",
            "hotspot_items": "content",
        }
        for dialect, expected in [(postgresql.dialect(), "TEXT"), (mysql.dialect(), "MEDIUMTEXT")]:
            for name, column in columns.items():
                with self.subTest(backend=dialect.name, table=name):
                    table = Base.metadata.tables[name]
                    ddl = str(CreateTable(table).compile(dialect=dialect))
                    self.assertIn(f"{column} {expected}", ddl)


@unittest.skipUnless(os.getenv("BIDMASTER_TEST_PG_DSN"), "set BIDMASTER_TEST_PG_DSN for PostgreSQL integration")
class TestPostgresBootstrap(unittest.IsolatedAsyncioTestCase):
    async def test_first_boot_and_repeat_keep_permissions_and_foreign_keys(self):
        db = await asyncpg.connect(os.environ["BIDMASTER_TEST_PG_DSN"])
        self.addAsyncCleanup(db.close)
        schema = "bidmaster_test_" + uuid4().hex
        await db.execute(f"CREATE SCHEMA {schema}")
        self.addAsyncCleanup(db.execute, f"DROP SCHEMA {schema} CASCADE")
        await db.execute(f"SET search_path TO {schema}")

        script = (Path(__file__).resolve().parents[1] / "db" / "init_pg.sql").read_text(encoding="utf-8")
        await db.execute(script)
        grants = "SELECT role_id, permission_id, id FROM rbac_role_permissions ORDER BY role_id, permission_id"
        before = await db.fetch(grants)
        self.assertEqual(len({row["role_id"] for row in before}), 4)
        await db.execute(script)
        self.assertEqual(await db.fetch(grants), before)

        await db.execute("INSERT INTO users (id, email, name) VALUES ('u', 'sample@example.test', 'demo')")
        await db.execute("INSERT INTO projects (id, user_id, name) VALUES ('p', 'u', 'demo')")
        content = "标书" * 20_000
        await db.execute(
            "INSERT INTO documents (id, project_id, file_path, parsed_content) VALUES ('d', 'p', 'demo.txt', $1)",
            content,
        )
        await db.execute("UPDATE projects SET tender_doc_id = 'd' WHERE id = 'p'")
        self.assertEqual(await db.fetchval("SELECT parsed_content FROM documents WHERE id = 'd'"), content)
        with self.assertRaises(asyncpg.ForeignKeyViolationError):
            await db.execute("UPDATE projects SET tender_doc_id = 'missing' WHERE id = 'p'")
        with self.assertRaises(asyncpg.ForeignKeyViolationError):
            await db.execute("UPDATE documents SET project_id = 'missing' WHERE id = 'd'")
