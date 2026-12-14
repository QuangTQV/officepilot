import asyncio

from apps.core.app.db import SessionLocal
from apps.core.app.rbac.seed import seed_rbac


async def main() -> None:
    async with SessionLocal() as session:
        await seed_rbac(session)
        await session.commit()


if __name__ == "__main__":
    asyncio.run(main())
