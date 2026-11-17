// dates — Calendar helpers on ISO dates (YYYY-MM-DD): leap years, weekdays, business days, Easter. (ChemQL standard library)

[[[
def _d_parse(value, name="date"):
    import datetime
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value).strip()[:10])
    except ValueError as exc:
        raise ValueError(name + " must be a valid ISO date such as 2026-10-24.") from exc

def _d_is_leap_year(year):
    """True if the year is a leap year."""
    import calendar
    return calendar.isleap(int(year))

def _d_days_in_month(year, month):
    """Number of days in a month."""
    import calendar
    if int(month) != month or not 1 <= month <= 12:
        raise ValueError("month must be 1-12.")
    return calendar.monthrange(int(year), int(month))[1]

def _d_day_of_year(date_text):
    """Day number within the year (1-366)."""
    return _d_parse(date_text).timetuple().tm_yday

def _d_week_number(date_text):
    """ISO week number (1-53)."""
    return _d_parse(date_text).isocalendar()[1]

def _d_quarter(date_text):
    """Calendar quarter (1-4)."""
    return (_d_parse(date_text).month - 1) // 3 + 1

def _d_weekday_name(date_text):
    """Name of the weekday, e.g. Saturday."""
    return _d_parse(date_text).strftime("%A")

def _d_month_name(month):
    """Name of a month (1-12)."""
    import calendar
    if int(month) != month or not 1 <= month <= 12:
        raise ValueError("month must be 1-12.")
    return calendar.month_name[int(month)]

def _d_is_weekend(date_text):
    """True for Saturday or Sunday."""
    return _d_parse(date_text).weekday() >= 5

def _d_add_months(date_text, months):
    """Add (or subtract) months, clamping to the end of shorter months."""
    import calendar
    day = _d_parse(date_text)
    index = day.year * 12 + day.month - 1 + int(months)
    year, month = divmod(index, 12)
    month += 1
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1])).isoformat()

def _d_add_years(date_text, years):
    """Add (or subtract) years; 29 February moves to 28 February in other years."""
    return _d_add_months(date_text, int(years) * 12)

def _d_start_of_month(date_text):
    """First day of the month."""
    return _d_parse(date_text).replace(day=1).isoformat()

def _d_end_of_month(date_text):
    """Last day of the month."""
    day = _d_parse(date_text)
    return day.replace(day=_d_days_in_month(day.year, day.month)).isoformat()

def _d_days_between(first_date, second_date):
    """Days from the first date to the second (negative if earlier)."""
    return (_d_parse(second_date, "second_date") - _d_parse(first_date, "first_date")).days

def _d_business_days_between(first_date, second_date):
    """Monday-Friday days from the first date up to, not including, the second."""
    import datetime
    a, b = _d_parse(first_date, "first_date"), _d_parse(second_date, "second_date")
    sign = 1
    if b < a:
        a, b, sign = b, a, -1
    count, day = 0, a
    while day < b:
        if day.weekday() < 5:
            count += 1
        day += datetime.timedelta(days=1)
    return sign * count

def _d_add_business_days(date_text, days):
    """Move forward (or back) by weekdays, skipping weekends."""
    import datetime
    day, remaining = _d_parse(date_text), int(days)
    step = 1 if remaining >= 0 else -1
    while remaining != 0:
        day += datetime.timedelta(days=step)
        if day.weekday() < 5:
            remaining -= step
    return day.isoformat()

def _d_age_years(birth_date, on_date=None):
    """Whole years between a birth date and another date (default: today)."""
    import datetime
    born = _d_parse(birth_date, "birth_date")
    now = datetime.date.today() if on_date is None else _d_parse(on_date, "on_date")
    return now.year - born.year - ((now.month, now.day) < (born.month, born.day))

def _d_date_range(start_date, end_date, step_days=1):
    """Dates from start to end inclusive, every step_days."""
    import datetime
    a, b = _d_parse(start_date, "start_date"), _d_parse(end_date, "end_date")
    if int(step_days) != step_days or step_days < 1:
        raise ValueError("step_days must be a positive integer.")
    out = []
    while a <= b:
        out.append(a.isoformat())
        a += datetime.timedelta(days=int(step_days))
    return out

def _d_format_date(date_text, pattern):
    """Format a date with strftime codes, e.g. %d %B %Y."""
    return _d_parse(date_text).strftime(pattern)

def _d_parse_date(text, pattern):
    """Read a date written with strftime codes and return it as an ISO date."""
    import datetime
    try:
        return datetime.datetime.strptime(text, pattern).date().isoformat()
    except ValueError as exc:
        raise ValueError("Text does not match the pattern.") from exc

def _d_easter(year):
    """Date of Easter Sunday (Gregorian calendar)."""
    import datetime
    y = int(year)
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month, day = divmod(h + el - 7 * m + 114, 31)
    return datetime.date(y, month, day + 1).isoformat()

def _d_unix_to_iso(seconds):
    """UTC date and time (ISO text) from Unix seconds."""
    import datetime
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None).isoformat()

def _d_iso_to_unix(iso_datetime):
    """Unix seconds from an ISO date or date-time (read as UTC)."""
    import datetime
    try:
        moment = datetime.datetime.fromisoformat(str(iso_datetime).strip())
    except ValueError as exc:
        raise ValueError("Invalid ISO date or date-time.") from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment.timestamp()
]]]

public func is_leap_year{year}
    return _d_is_leap_year(year)
endfunc

public func days_in_month{year, month}
    return _d_days_in_month(year, month)
endfunc

public func day_of_year{date_text}
    return _d_day_of_year(date_text)
endfunc

public func week_number{date_text}
    return _d_week_number(date_text)
endfunc

public func quarter{date_text}
    return _d_quarter(date_text)
endfunc

public func weekday_name{date_text}
    return _d_weekday_name(date_text)
endfunc

public func month_name{month}
    return _d_month_name(month)
endfunc

public func is_weekend{date_text}
    return _d_is_weekend(date_text)
endfunc

public func add_months{date_text, months}
    return _d_add_months(date_text, months)
endfunc

public func add_years{date_text, years}
    return _d_add_years(date_text, years)
endfunc

public func start_of_month{date_text}
    return _d_start_of_month(date_text)
endfunc

public func end_of_month{date_text}
    return _d_end_of_month(date_text)
endfunc

public func days_between{first_date, second_date}
    return _d_days_between(first_date, second_date)
endfunc

public func business_days_between{first_date, second_date}
    return _d_business_days_between(first_date, second_date)
endfunc

public func add_business_days{date_text, days}
    return _d_add_business_days(date_text, days)
endfunc

public func age_years{birth_date, on_date?}
    return _d_age_years(birth_date, on_date)
endfunc

public func date_range{start_date, end_date, step_days=1}
    return _d_date_range(start_date, end_date, step_days)
endfunc

public func format_date{date_text, pattern}
    return _d_format_date(date_text, pattern)
endfunc

public func parse_date{text, pattern}
    return _d_parse_date(text, pattern)
endfunc

public func easter{year}
    return _d_easter(year)
endfunc

public func unix_to_iso{seconds}
    return _d_unix_to_iso(seconds)
endfunc

public func iso_to_unix{iso_datetime}
    return _d_iso_to_unix(iso_datetime)
endfunc
