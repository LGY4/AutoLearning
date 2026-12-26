"""List / remove local verification accounts (verify_deg, probe_*, smoke_*) and their data.

Usage (from backend/):
    python -m app.ops.cleanup_test_data            # dry-run (default)
    python -m app.ops.cleanup_test_data --apply    # actually delete

Deletion walks the foreign-key graph (children first) inside one transaction, so
rows in tables such as agent_event_log / resource_version are removed before
their parents. On any error the transaction is rolled back.
"""
from __future__ import annotations

import argparse
import sys

TEST_USERNAMES = {"verify_deg"}


def _is_test_user(username: str) -> bool:
    return username in TEST_USERNAMES or username.startswith(("probe_", "smoke_"))


def _fk_children(db, table: str) -> list[tuple[str, str]]:
    from sqlalchemy import text

    rows = db.execute(text(
        "SELECT DISTINCT kcu.table_name, kcu.column_name "
        "FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name "
        "JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = tc.constraint_name "
        "WHERE tc.constraint_type = 'FOREIGN KEY' AND ccu.table_name = :t AND ccu.column_name = 'id'"
    ), {"t": table}).fetchall()
    return [(r[0], r[1]) for r in rows]


def _pk_columns(db, table: str) -> list[str]:
    from sqlalchemy import text

    rows = db.execute(text(
        "SELECT kcu.column_name FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name "
        "WHERE tc.table_name = :t AND tc.constraint_type = 'PRIMARY KEY'"
    ), {"t": table}).fetchall()
    return [r[0] for r in rows]


def _delete_cascade(db, table: str, ids: list, seen: set) -> None:
    from sqlalchemy import text

    if not ids:
        return
    key = (table, tuple(sorted(str(i) for i in ids)))
    if key in seen:
        return
    seen.add(key)

    for child_table, child_col in _fk_children(db, table):
        if child_table == table:
            continue
        child_pk = _pk_columns(db, child_table)
        if len(child_pk) != 1:
            continue  # composite/no PK tables are rare; DB constraint will surface if blocking
        pk = child_pk[0]
        child_ids = [
            r[0] for r in db.execute(text(
                f'SELECT DISTINCT "{pk}" FROM "{child_table}" WHERE "{child_col}" = ANY(CAST(:ids AS uuid[]))'
            ), {"ids": [str(i) for i in ids]}).fetchall()
        ]
        if child_ids:
            _delete_cascade(db, child_table, child_ids, seen)

    db.execute(text(f'DELETE FROM "{table}" WHERE "id" = ANY(CAST(:ids AS uuid[]))'), {"ids": [str(i) for i in ids]})


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean local verification users and their data.")
    parser.add_argument("--apply", action="store_true", help="Actually delete (default is dry-run).")
    args = parser.parse_args()

    from sqlalchemy import select, text

    from app.db.models import AppUser
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        users = [u for u in db.scalars(select(AppUser)).all() if _is_test_user(u.username)]
        if not users:
            print("No verification users found.")
            return 0
        print(f"Found {len(users)} verification user(s):")
        for u in users:
            res_count = db.execute(
                text("SELECT COUNT(*) FROM learning_resource WHERE user_id = :uid"), {"uid": u.id}
            ).scalar() or 0
            print(f"  - {u.username} ({u.id}) resources={res_count}")
        if not args.apply:
            print("\nDry-run only. Re-run with --apply to delete.")
            return 0

        try:
            _delete_cascade(db, "app_user", [u.id for u in users], set())
            db.commit()
            print("Deleted verification users and all dependent rows.")
            return 0
        except Exception as exc:
            db.rollback()
            print(f"Delete failed, rolled back: {str(exc)[:400]}")
            return 1


if __name__ == "__main__":
    sys.exit(main())
