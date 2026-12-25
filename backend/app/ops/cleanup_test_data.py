"""List / remove local verification accounts (verify_deg, probe_*) and their data.

Usage (from backend/):
    python -m app.ops.cleanup_test_data            # dry-run (default)
    python -m app.ops.cleanup_test_data --apply    # actually delete

Deletion order follows foreign keys discovered in the database; if a constraint
blocks deletion the transaction is rolled back and the failing constraint is shown.
"""
from __future__ import annotations

import argparse
import sys

TEST_USERNAMES = {"verify_deg"}


def _is_test_user(username: str) -> bool:
    return username in TEST_USERNAMES or username.startswith("probe_")


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean local verification users and their resources.")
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

        # Collect all child tables that reference app_user (or other test-user data)
        fk_tables = [
            row[0]
            for row in db.execute(text(
                "SELECT DISTINCT tc.table_name FROM information_schema.table_constraints tc "
                "JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name "
                "JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = tc.constraint_name "
                "WHERE tc.constraint_type = 'FOREIGN KEY' AND ccu.table_name = 'app_user' "
                "AND ccu.column_name = 'id'"
            )).fetchall()
        ]
        try:
            for u in users:
                # Delete grandchildren first: rows that reference this user's rows
                db.execute(text(
                    "DELETE FROM resource_version WHERE resource_id IN "
                    "(SELECT id FROM learning_resource WHERE user_id = :uid)"
                ), {"uid": u.id})
                for table in fk_tables:
                    cols = [c[0] for c in db.execute(text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = :t AND column_name IN ('user_id', 'owner_id', 'created_by')"
                    ), {"t": table}).fetchall()]
                    for col in cols:
                        db.execute(text(f'DELETE FROM "{table}" WHERE "{col}" = :uid'), {"uid": u.id})
                db.execute(text("DELETE FROM app_user WHERE id = :uid"), {"uid": u.id})
                print(f"Deleted {u.username}")
            db.commit()
            print("Done.")
            return 0
        except Exception as exc:
            db.rollback()
            print(f"Delete failed, rolled back: {str(exc)[:300]}")
            return 1


if __name__ == "__main__":
    sys.exit(main())
