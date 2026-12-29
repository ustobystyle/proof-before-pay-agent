"""The rules. Plain Python and whole cents: no language model touches an amount."""


def _whole(value, minimum=0):
    """An int at or above minimum, or None. True and 1.0 are not whole numbers here."""
    return value if type(value) is int and value >= minimum else None


def review(orders, bills, slips):
    """Match every bill against its order and its delivery slips.

    Returns one result per bill, in the order the bills are given, plus totals.
    """
    order_by_id = {}
    for order in orders:
        if isinstance(order, dict) and order.get("order"):
            order_by_id.setdefault(str(order["order"]), order)

    # Which pieces of each order have a slip. A set, so a slip filed twice counts once.
    proven = {}
    for slip in slips:
        if not isinstance(slip, dict):
            continue
        order = order_by_id.get(str(slip.get("order")))
        piece = _whole(slip.get("piece"), 1)
        if order and piece and piece <= (_whole(order.get("quantity")) or 0):
            proven.setdefault(str(order["order"]), set()).add(piece)

    seen, covered, results = set(), {}, []
    for bill in bills:
        if not isinstance(bill, dict):
            continue
        order_id = str(bill.get("order") or "")
        order = order_by_id.get(order_id)
        quantity, unit = _whole(bill.get("quantity"), 1), _whole(bill.get("unit_cents"), 1)
        billed = (quantity or 0) * (unit or 0)
        result = {"bill": str(bill.get("bill") or "?"), "shop": bill.get("shop"), "item": bill.get("item"),
                  "order": order_id or None, "billed_cents": billed, "pay_cents": 0,
                  "hold_cents": 0, "blocked_cents": 0, "missing_pieces": []}
        key = (str(bill.get("shop") or "").strip().lower(), result["bill"].strip().lower())

        if not quantity or not unit or not bill.get("bill"):
            result.update(status="unreadable", blocked_cents=billed,
                          reason="This bill is missing its number, quantity or price.")
        elif key in seen:
            result.update(status="duplicate", reason="Already counted this bill. It adds $0.")
        elif not order:
            result.update(status="no_order", blocked_cents=billed, reason="Nobody ordered this.")
        elif unit != order.get("unit_cents"):
            result.update(status="price_differs", hold_cents=billed,
                          reason="The price on the bill is not the price on the order.")
        else:
            pieces = proven.get(order_id, set())
            already = covered.get(order_id, 0)
            payable = max(0, min(quantity, len(pieces) - already))
            covered[order_id] = already + payable
            held = quantity - payable
            missing = [n for n in range(1, (_whole(order.get("quantity")) or 0) + 1) if n not in pieces]
            result.update(pay_cents=payable * unit, hold_cents=held * unit, missing_pieces=missing,
                          status="hold" if held else "pay",
                          reason="Waiting for delivery slips." if held else "Every piece has a delivery slip.")
        seen.add(key)
        results.append(result)

    return {"bills": results,
            "pay_cents": sum(r["pay_cents"] for r in results),
            "hold_cents": sum(r["hold_cents"] for r in results),
            "blocked_cents": sum(r["blocked_cents"] for r in results),
            "proven_pieces": {k: sorted(v) for k, v in proven.items()}}


def what_if(case, orders, bills, slips):
    """The same rules on an altered copy of the inbox. Nothing is saved or sent."""
    orders, bills, slips = list(orders), list(bills), list(slips)
    if case == "delivered":
        have = {(str(s.get("order")), s.get("piece")) for s in slips if isinstance(s, dict)}
        slips += [{"order": o["order"], "piece": n} for o in orders if isinstance(o, dict) and o.get("order")
                  for n in range(1, (_whole(o.get("quantity")) or 0) + 1) if (str(o["order"]), n) not in have]
    elif case == "twice":
        bills += bills[:1]
    elif case == "fruitcake":
        bills.append({"bill": "9001", "shop": "Mystery Fruitcake Co", "order": None,
                      "item": "fruitcake", "quantity": 3, "unit_cents": 2000})
    else:
        raise ValueError("unknown case")
    return review(orders, bills, slips)


CASES = ("delivered", "twice", "fruitcake")
