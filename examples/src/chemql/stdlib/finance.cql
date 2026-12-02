// finance — Interest, loans, present value, and investment calculations. Rates are fractions (0.05 = 5%). (ChemQL standard library)

[[[
def _f_simple_interest(principal, rate, years):
    """Interest earned with no compounding."""
    return principal * rate * years

def _f_compound_interest(principal, rate, years, periods_per_year=1):
    """Final amount with interest compounded periods_per_year times a year."""
    if periods_per_year < 1:
        raise ValueError("periods_per_year must be at least 1.")
    return principal * (1 + rate / periods_per_year) ** (periods_per_year * years)

def _f_continuous_compound(principal, rate, years):
    """Final amount with continuous compounding."""
    import math
    return principal * math.exp(rate * years)

def _f_future_value(present, rate, years):
    """Value after growing at a yearly rate."""
    return present * (1 + rate) ** years

def _f_present_value(future, rate, years):
    """Today's value of an amount received in the future."""
    return future / (1 + rate) ** years

def _f_loan_payment(principal, annual_rate, years, payments_per_year=12):
    """Regular payment that repays a loan."""
    n = years * payments_per_year
    if n <= 0:
        raise ValueError("years must be positive.")
    r = annual_rate / payments_per_year
    return principal / n if r == 0 else principal * r / (1 - (1 + r) ** (-n))

def _f_loan_schedule(principal, annual_rate, years, payments_per_year=12):
    """Each payment's split into interest and principal, with the remaining balance."""
    payment = _f_loan_payment(principal, annual_rate, years, payments_per_year)
    r = annual_rate / payments_per_year
    balance, rows = principal, []
    for number in range(1, int(round(years * payments_per_year)) + 1):
        interest = balance * r
        paid = payment - interest
        balance = max(balance - paid, 0.0) if number < years * payments_per_year else 0.0
        rows.append({"payment": number, "interest": interest, "principal": paid, "balance": balance})
    return rows

def _f_annuity_future_value(payment, rate, periods):
    """Value of equal payments made at the end of each period."""
    return payment * periods if rate == 0 else payment * ((1 + rate) ** periods - 1) / rate

def _f_npv(rate, cash_flows):
    """Net present value; the first cash flow happens now."""
    return sum(cf / (1 + rate) ** t for t, cf in enumerate(cash_flows))

def _f_irr(cash_flows):
    """Internal rate of return of a series of cash flows."""
    if not (any(c < 0 for c in cash_flows) and any(c > 0 for c in cash_flows)):
        raise ValueError("cash_flows needs both negative and positive values.")
    low, high = -0.999999, 1.0
    while _f_npv(high, cash_flows) > 0 and high < 1e6:
        high *= 2
    if _f_npv(low, cash_flows) * _f_npv(high, cash_flows) > 0:
        raise ValueError("No internal rate of return found.")
    for _ in range(300):
        mid = (low + high) / 2
        if _f_npv(low, cash_flows) * _f_npv(mid, cash_flows) <= 0:
            high = mid
        else:
            low = mid
    return (low + high) / 2

def _f_cagr(start_value, end_value, years):
    """Compound annual growth rate."""
    if start_value <= 0 or end_value <= 0 or years <= 0:
        raise ValueError("values and years must be positive.")
    return (end_value / start_value) ** (1 / years) - 1

def _f_percent_change(old, new):
    """Percent change from old to new."""
    if old == 0:
        raise ValueError("old value cannot be zero.")
    return (new - old) / abs(old) * 100.0

def _f_rule_of_72(rate_percent):
    """Approximate years to double at a yearly rate given in percent."""
    if rate_percent <= 0:
        raise ValueError("rate must be positive.")
    return 72.0 / rate_percent

def _f_break_even_units(fixed_costs, price, variable_cost):
    """Units that must be sold to cover fixed costs."""
    if price <= variable_cost:
        raise ValueError("price must exceed variable cost.")
    return fixed_costs / (price - variable_cost)

def _f_apr_to_apy(apr, periods_per_year=12):
    """Effective annual rate from a nominal rate."""
    return (1 + apr / periods_per_year) ** periods_per_year - 1
]]]

public func simple_interest{principal, rate, years}
    return _f_simple_interest(principal, rate, years)
endfunc

public func compound_interest{principal, rate, years, periods_per_year=1}
    return _f_compound_interest(principal, rate, years, periods_per_year)
endfunc

public func continuous_compound{principal, rate, years}
    return _f_continuous_compound(principal, rate, years)
endfunc

public func future_value{present, rate, years}
    return _f_future_value(present, rate, years)
endfunc

public func present_value{future, rate, years}
    return _f_present_value(future, rate, years)
endfunc

public func loan_payment{principal, annual_rate, years, payments_per_year=12}
    return _f_loan_payment(principal, annual_rate, years, payments_per_year)
endfunc

public func loan_schedule{principal, annual_rate, years, payments_per_year=12}
    return _f_loan_schedule(principal, annual_rate, years, payments_per_year)
endfunc

public func annuity_future_value{payment, rate, periods}
    return _f_annuity_future_value(payment, rate, periods)
endfunc

public func npv{rate, cash_flows}
    return _f_npv(rate, cash_flows)
endfunc

public func irr{cash_flows}
    return _f_irr(cash_flows)
endfunc

public func cagr{start_value, end_value, years}
    return _f_cagr(start_value, end_value, years)
endfunc

public func percent_change{old, new}
    return _f_percent_change(old, new)
endfunc

public func rule_of_72{rate_percent}
    return _f_rule_of_72(rate_percent)
endfunc

public func break_even_units{fixed_costs, price, variable_cost}
    return _f_break_even_units(fixed_costs, price, variable_cost)
endfunc

public func apr_to_apy{apr, periods_per_year=12}
    return _f_apr_to_apy(apr, periods_per_year)
endfunc
