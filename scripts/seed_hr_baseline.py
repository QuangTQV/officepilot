from __future__ import annotations

import asyncio
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.db import SessionLocal
from apps.core.app.models.hr import Company, PublicHoliday

DEFAULT_COMPANIES: tuple[dict[str, str | None], ...] = (
    {
        "code": "ASG",
        "name": "A-Star Group",
        "tax_code": None,
        "address": "Tầng 6, tòa nhà Ba Đình - ICT, Hà Nội",
    },
    {
        "code": "ASTAR_X",
        "name": "A-STAR X",
        "tax_code": None,
        "address": "Tầng 6, tòa nhà Ba Đình - ICT, Hà Nội",
    },
)

DEFAULT_VN_HOLIDAYS: tuple[tuple[date, str, bool], ...] = (
    # 2026 Vietnam statutory holidays
    (date(2026, 1, 1), "Tết Dương lịch 2026", False),
    (date(2026, 2, 16), "Nghỉ Tết Nguyên đán Bính Ngọ (29 Tết)", False),
    (date(2026, 2, 17), "Mùng 1 Tết Nguyên đán Bính Ngọ", False),
    (date(2026, 2, 18), "Mùng 2 Tết Nguyên đán Bính Ngọ", False),
    (date(2026, 2, 19), "Mùng 3 Tết Nguyên đán Bính Ngọ", False),
    (date(2026, 2, 20), "Mùng 4 Tết Nguyên đán Bính Ngọ", False),
    (date(2026, 4, 26), "Giỗ Tổ Hùng Vương (10/3 âm lịch)", False),
    (date(2026, 4, 27), "Nghỉ bù Giỗ Tổ Hùng Vương", False),
    (date(2026, 4, 30), "Ngày Giải phóng miền Nam 30/4", False),
    (date(2026, 5, 1), "Ngày Quốc tế Lao động 1/5", False),
    (date(2026, 9, 1), "Nghỉ lễ Quốc khánh", False),
    (date(2026, 9, 2), "Ngày Quốc khánh 2/9", False),
    # 2027 Vietnam statutory holidays
    (date(2027, 1, 1), "Tết Dương lịch 2027", False),
    (date(2027, 2, 5), "Nghỉ Tết Nguyên đán Đinh Mùi (29 Tết)", False),
    (date(2027, 2, 6), "Mùng 1 Tết Nguyên đán Đinh Mùi", False),
    (date(2027, 2, 7), "Mùng 2 Tết Nguyên đán Đinh Mùi", False),
    (date(2027, 2, 8), "Mùng 3 Tết Nguyên đán Đinh Mùi", False),
    (date(2027, 2, 9), "Mùng 4 Tết Nguyên đán Đinh Mùi", False),
    (date(2027, 2, 10), "Nghỉ bù Tết Nguyên đán Đinh Mùi", False),
    (date(2027, 2, 11), "Nghỉ bù Tết Nguyên đán Đinh Mùi", False),
    (date(2027, 4, 16), "Giỗ Tổ Hùng Vương (10/3 âm lịch)", False),
    (date(2027, 4, 30), "Ngày Giải phóng miền Nam 30/4", False),
    (date(2027, 5, 1), "Ngày Quốc tế Lao động 1/5", False),
    (date(2027, 5, 3), "Nghỉ bù Ngày Quốc tế Lao động", False),
    (date(2027, 9, 2), "Ngày Quốc khánh 2/9", False),
    (date(2027, 9, 3), "Nghỉ lễ Quốc khánh", False),
)


async def seed_baseline(session: AsyncSession) -> dict[str, int]:
    companies_added = 0
    for item in DEFAULT_COMPANIES:
        existing = await session.scalar(select(Company).where(Company.code == item["code"]))
        if existing is None:
            session.add(
                Company(
                    code=str(item["code"]),
                    name=str(item["name"]),
                    tax_code=item["tax_code"],
                    address=item["address"],
                )
            )
            companies_added += 1

    holidays_added = 0
    for holiday_date, name, is_working_override in DEFAULT_VN_HOLIDAYS:
        existing_holiday = await session.scalar(
            select(PublicHoliday).where(PublicHoliday.holiday_date == holiday_date)
        )
        if existing_holiday is None:
            session.add(
                PublicHoliday(
                    holiday_date=holiday_date,
                    name=name,
                    year=holiday_date.year,
                    is_working_day_override=is_working_override,
                )
            )
            holidays_added += 1

    await session.commit()
    return {"companies_added": companies_added, "holidays_added": holidays_added}


async def _main() -> None:
    async with SessionLocal() as session:
        result = await seed_baseline(session)
    print(
        f"Seeded baseline: companies_added={result['companies_added']}, "
        f"holidays_added={result['holidays_added']}"
    )


if __name__ == "__main__":
    asyncio.run(_main())
