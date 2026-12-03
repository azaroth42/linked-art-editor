"""Create a second person for the e2e suite and print ``{"id", "display_name", "token"}``.

The e2e ``lae api`` runs with the development login bypass (``LAE_DEV_USER``), so every browser
request is the one dev user. A test that needs someone else (Step 2.9: a mentioned user sees the
notification) creates that person here, in the database of the e2e API (``LAE_DATABASE_URL``),
with an API token carrying every permission of their role, and sends the token as a bearer
header: a bearer token wins over the dev user (``lae.auth.permissions.authenticate_request``).

    uv run --project backend --locked python scripts/seed_e2e_user.py --name "Bea" --role Collaborator

Every run creates a new user (a fresh ``subject``), so tests running in parallel never share one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets

try:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from lae.auth import ROLE_PERMISSIONS
    from lae.auth.tokens import generate_token, hash_token
    from lae.db.models import ApiToken, Role, User, UserRole
    from lae.settings import Settings, get_settings
except ModuleNotFoundError as exc:  # pragma: no cover - wrong interpreter
    raise SystemExit(
        f"{exc}. Run with the backend environment: "
        "uv run --project backend python scripts/seed_e2e_user.py"
    ) from exc


async def create(name: str, role: str, settings: Settings) -> dict[str, str]:
    """Insert the user, their role and a token (one transaction); return what the test needs."""
    engine = create_async_engine(settings.database_url)
    token = generate_token()
    try:
        async with AsyncSession(engine) as session, session.begin():
            role_id = await session.scalar(select(Role.id).where(Role.name == role))
            if role_id is None:
                raise SystemExit(f"no role {role!r}")
            user = User(subject=f"e2e:{secrets.token_hex(8)}", display_name=name)
            session.add(user)
            await session.flush()
            session.add(UserRole(user_id=user.id, role_id=role_id))
            session.add(
                ApiToken(
                    user_id=user.id,
                    name="e2e",
                    token_hash=hash_token(token),
                    scopes=sorted(ROLE_PERMISSIONS[role]),
                )
            )
            user_id = str(user.id)
    finally:
        await engine.dispose()
    return {"id": user_id, "display_name": name, "token": token}


def main(argv: list[str] | None = None) -> int:
    """Parse the arguments, create the user and print it as JSON."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", required=True, help="display name")
    parser.add_argument("--role", required=True, choices=sorted(ROLE_PERMISSIONS))
    args = parser.parse_args(argv)
    print(json.dumps(asyncio.run(create(args.name, args.role, get_settings()))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
