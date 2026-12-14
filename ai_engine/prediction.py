
"""Household electricity forecasting and Tamil Nadu tariff estimates."""

from statistics import median


def estimate_tn_domestic_amount(units):
    """
    Calculate an indicative Tamil Nadu domestic bi-monthly tariff estimate.

    IMPORTANT:
    This estimate assumes the supplied units represent a two-month
    domestic billing period. It excludes fixed charges, arrears,
    adjustments, subsidies and other bill-specific entries.
    """
    units = max(0.0, float(units))

    if units <= 500:
        remaining = max(0.0, units - 200)
        slabs = [(200, 4.70), (100, 6.30)]
    else:
        remaining = max(0.0, units - 100)
        slabs = [
            (300, 4.70),
            (100, 6.30),
            (100, 8.40),
            (200, 9.45),
            (200, 10.50),
            (float("inf"), 11.55),
        ]

    amount = 0.0

    for limit, rate in slabs:
        if remaining <= 0:
            break

        slab_units = min(remaining, limit)
        amount += slab_units * rate
        remaining -= slab_units

    return round(amount + 0.000001, 2)


def forecast_periods(bills, target_periods):
    """
    Forecast each target month using only the supplied user's bill history.
    Also calculate an indicative tariff amount for each forecast.
    """
    if len(bills) < 3:
        return {
            "status": "error",
            "message": "At least 3 genuine bill readings are required."
        }

    records = sorted(
        bills,
        key=lambda b: (
            int(b["billing_year"]),
            int(b["billing_month"])
        )
    )

    try:
        values = [
            max(0.0, float(b["units_kwh"]))
            for b in records
        ]
    except (TypeError, ValueError, KeyError):
        return {
            "status": "error",
            "message": "Invalid bill history values."
        }

    recent = values[-6:]

    weights = list(range(1, len(recent) + 1))

    weighted = (
        sum(v * w for v, w in zip(recent, weights))
        / sum(weights)
    )

    overall_median = median(values)

    baseline = max(
        0.0,
        weighted * 0.70 + overall_median * 0.30
    )

    # Robust trend from recent consecutive readings.
    differences = [
        recent[i] - recent[i - 1]
        for i in range(1, len(recent))
    ]

    trend = median(differences) if differences else 0.0

    # Month-wise seasonal pattern.
    month_values = {}

    for bill, value in zip(records, values):
        month = int(bill["billing_month"])
        month_values.setdefault(month, []).append(value)

    forecasts = []
    previous = values[-1]

    for step, (month, year) in enumerate(
        target_periods,
        start=1
    ):
        damped_trend = trend * (0.5 ** (step - 1))

        candidate = baseline + damped_trend

        seasonal_values = month_values.get(int(month), [])

        seasonal_used = (
            len(seasonal_values) >= 2
            and overall_median > 0
        )

        if seasonal_used:
            seasonal_factor = (
                median(seasonal_values) / overall_median
            )

            seasonal_factor = min(
                1.20,
                max(0.80, seasonal_factor)
            )

            candidate *= seasonal_factor

        # Limit sudden month-to-month jumps.
        change_cap = max(30.0, baseline * 0.15)

        candidate = min(
            previous + change_cap,
            max(previous - change_cap, candidate)
        )

        predicted_units = round(
            max(0.0, candidate),
            2
        )

        # NEW: Calculate indicative tariff amount.
        predicted_amount = estimate_tn_domestic_amount(
            predicted_units
        )

        forecasts.append({
            "target_month": int(month),
            "target_year": int(year),
            "predicted_units": predicted_units,
            "predicted_amount": predicted_amount,
            "seasonal_used": seasonal_used,
            "confidence": (
                "Moderate" if len(values) >= 6 else "Limited"
            ),
        })

        previous = predicted_units

    return {
        "status": "success",
        "model": "Damped Household Trend with Seasonal Adjustment",
        "history_count": len(values),
        "forecasts": forecasts,
        "note": (
            "Forecasts use this household's historical readings, "
            "a damped recent trend and seasonal adjustment where "
            "at least two matching calendar-month readings exist. "
            "Sudden changes are constrained. Indicative EB amounts "
            "assume the predicted units represent a two-month "
            "Tamil Nadu domestic billing period. Actual bills may "
            "differ because of tariff rules, fixed charges, subsidies, "
            "arrears and other bill-specific adjustments."
        )
    }


def predict_next(user_units, model_dir=None, tariff_rate=None):
    """Backward-compatible single-period prediction."""

    try:
        values = [
            float(value)
            for value in user_units
        ]

    except (TypeError, ValueError):
        return {
            "status": "error",
            "message": "Invalid usage values."
        }

    if len(values) < 3 or any(value < 0 for value in values):
        return {
            "status": "error",
            "message": (
                "At least 3 valid non-negative bill readings "
                "are required."
            )
        }

    recent = values[-6:]

    weights = list(range(1, len(recent) + 1))

    weighted = (
        sum(v * w for v, w in zip(recent, weights))
        / sum(weights)
    )

    units = round(
        max(
            0.0,
            weighted * 0.70 + median(values) * 0.30
        ),
        2
    )

    # NEW: Calculate indicative tariff amount.
    predicted_amount = estimate_tn_domestic_amount(units)

    return {
        "status": "success",
        "model": "Household Historical Trend Estimate",
        "predicted_units": units,
        "predicted_amount": predicted_amount,
        "history_count": len(values),
        "note": (
            "Indicative household historical trend estimate. "
            "The EB amount assumes a two-month Tamil Nadu "
            "domestic billing period."
        )
    }
