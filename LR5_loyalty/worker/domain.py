def calculate(kind, balance, amount=None, points=None, purchase=None, returned=False,
              customer_id=None):
    """Вернуть изменение баланса и причину отказа."""
    if kind == "purchase":
        if purchase:
            return 0, "duplicate_purchase"
        numerator, denominator = amount.as_integer_ratio()
        return numerator // (20 * denominator), None

    if kind == "return":
        if not purchase:
            return 0, "purchase_not_found"
        if purchase["customer_id"] != customer_id:
            return 0, "customer_mismatch"
        if returned:
            return 0, "already_returned"
        return -int(purchase["points_delta"]), None

    numerator, denominator = amount.as_integer_ratio()
    if points * 10 * denominator > numerator * 3:
        return 0, "limit_exceeded"
    if points > balance:
        return 0, "insufficient_balance"
    return -points, None
