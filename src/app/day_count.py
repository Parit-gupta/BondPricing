from datetime import date

from app.schemas import DayCountConvention


def year_fraction(start: date, end: date, convention: DayCountConvention) -> float:
    if convention is DayCountConvention.THIRTY_360:
        start_day = min(start.day, 30)
        end_day = 30 if end.day == 31 and start_day >= 30 else end.day
        return (
            (end.year - start.year) * 360 + (end.month - start.month) * 30 + end_day - start_day
        ) / 360

    if convention is DayCountConvention.THIRTY_E_360:
        start_day = min(start.day, 30)
        end_day = min(end.day, 30)
        return (
            (end.year - start.year) * 360 + (end.month - start.month) * 30 + end_day - start_day
        ) / 360

    if convention is DayCountConvention.ACT_360:
        return (end - start).days / 360.0

    if convention in (DayCountConvention.ACT_365, DayCountConvention.ACT_365F):
        return (end - start).days / 365.0

    if start >= end:
        denominator = 366.0 if _is_leap_year(start.year) else 365.0
        return (end - start).days / denominator

    fraction = 0.0
    cursor = start
    while cursor < end:
        next_year = date(cursor.year + 1, 1, 1)
        segment_end = min(end, next_year)
        fraction += (segment_end - cursor).days / (366.0 if _is_leap_year(cursor.year) else 365.0)
        cursor = segment_end
    return fraction


def _is_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
