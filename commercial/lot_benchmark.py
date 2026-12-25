"""Time synthetic fragmented account transactions on isolated commercial files."""

from time import perf_counter

from commercial.tests.test_loyalty import DAY, LoyaltyTests


def measure(size: int, expire: bool) -> None:
    """Time one committed account refresh or debit, excluding fixture setup."""
    fixture = LoyaltyTests()
    try:
        fixture.setUp()
        with fixture.db.transaction(write=True) as conn:
            engine = fixture.engine(conn)
            member = engine._member("a")
            for index in range(size):
                engine._post(member, "adjustment", 1, str(index), {})
        if expire:
            fixture.ts += 8 * DAY
        start = perf_counter()
        with fixture.db.transaction(write=True) as conn:
            engine = fixture.engine(conn)
            if expire:
                engine.account("a")
            else:
                engine.adjust("a", -size)
            query = (
                "SELECT count(*) FROM loyalty_movement WHERE kind='expiry'"
                if expire
                else "SELECT count(*) FROM loyalty_allocation"
            )
            fixture.assertEqual(conn.execute(query).fetchone()[0], size)
        elapsed = perf_counter() - start
        with fixture.db.transaction(write=True) as conn:
            engine = fixture.engine(conn)
            fixture.assertEqual(engine.account("a")["available"], 0)
            fixture.assertEqual(engine.reconcile()["mismatches"], 0)
        print("expiry" if expire else "debit", size, round(1000 * elapsed, 2), "ms")
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    for lots in (100, 1000, 10000):
        measure(lots, True)
        measure(lots, False)
