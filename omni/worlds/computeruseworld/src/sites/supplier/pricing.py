# Tarnwick Supply pricing rules (tiers, contract price, freight, tax), shared by the seed and the server
"""How Tarnwick Supply prices an order.

Plain words: each product has a list price and cheaper prices for bigger quantities (tiers); some products also
have Fernlow's contract price. A line costs the lowest price that applies. Ground freight is free from $750 of
goods, otherwise it depends on weight; furniture by truck (LTL) and faster services cost more; will-call pickup is
free. Oregon has no sales tax; Washington addresses pay 8.7%. The seed generator and the server both use these
functions, so the totals on every page and every PDF agree.
"""

SHIP_METHODS = [
    ("Ground", "Ground (3 to 5 business days)"),
    ("2nd Day", "2nd Day Air"),
    ("Next Day", "Next Day Air"),
    ("LTL Freight", "LTL Freight, liftgate (furniture and pallets)"),
    ("Will Call", "Will call pickup, Portland DC"),
]
SHIP_METHOD_NAMES = [m[0] for m in SHIP_METHODS]
TAX_BP = {"WA": 870}  # basis points by ship-to state; every other state 0
FREE_GROUND_CENTS = 75000


def unit_price(tiers, qty, contract_cents=None):
    """The unit price for `qty`: the best tier reached, or the contract price when lower."""
    best = None
    for min_qty, cents in sorted(tiers):
        if qty >= min_qty:
            best = cents
    if best is None and tiers:
        best = sorted(tiers)[0][1]
    if contract_cents is not None and (best is None or contract_cents < best):
        return contract_cents
    return best


def freight(method, subtotal_cents, weight_lb, free_ground_cents=FREE_GROUND_CENTS):
    w = max(0.0, float(weight_lb or 0))
    if method == "Will Call":
        return 0
    if method == "Ground":
        if subtotal_cents >= free_ground_cents:
            return 0
        return int(round(995 + 45 * w))
    if method == "2nd Day":
        return int(round(2495 + 110 * w))
    if method == "Next Day":
        return int(round(3995 + 185 * w))
    if method == "LTL Freight":
        return int(round(14500 + 18 * w))
    return int(round(995 + 45 * w))


def tax(state, subtotal_cents, freight_cents):
    bp = TAX_BP.get((state or "").upper(), 0)
    return int(round((subtotal_cents + freight_cents) * bp / 10000.0))


def totals(lines, method, state, free_ground_cents=FREE_GROUND_CENTS, discount=0, free_method=None):
    """lines: [(qty, unit_cents, weight_lb_each)] -> dict of subtotal, discount, freight, tax, total, weight.

 A promotion's discount comes off the goods before freight and tax are worked out (so free ground freight and
 Washington tax use the discounted goods); a free-shipping promotion names the one method it makes free."""
    sub = sum(q * u for q, u, _w in lines)
    wt = sum(q * (w or 0) for q, _u, w in lines)
    discount = max(0, min(int(discount or 0), sub))
    goods = sub - discount
    fr = 0 if (free_method and method == free_method) else freight(method, goods, wt, free_ground_cents)
    tx = tax(state, goods, fr)
    return {"subtotal": sub, "discount": discount, "freight": fr, "tax": tx, "total": goods + fr + tx, "weight": round(wt, 1)}
