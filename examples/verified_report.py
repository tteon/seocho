"""Inspect the routes and usage of the offline shop from seocho demo."""

from seocho.cli.demo import DATA, OUTPUT, READER, REPORT, shop
from seocho.semantic_layer.verified_sql import Change


def main() -> None:
    with shop() as (db, _, key, router):
        original = router.run(READER, db, DATA, OUTPUT, plan=REPORT)
        revised = router.run(
            READER, db, DATA, OUTPUT, previous=key, changes=(Change("year", 2024, 2025),)
        )
        for report in (original, revised):
            print(report.route, report.rows, report.usage)


if __name__ == "__main__":
    main()
