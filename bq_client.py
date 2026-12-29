import sqlite3

from google.api_core import exceptions
from google.cloud import bigquery

from analysis_plan import compile_query


class SyntaxFailure(Exception):
    pass


class BudgetExceeded(Exception):
    pass


class BigQueryRunner:
    def __init__(self, project, cap=250_000_000):
        self.client = bigquery.Client(project=project)
        self.cap = cap

    def run(self, plan, categories, trace, log, repair=False):
        sql, values = compile_query(plan, categories, repair=repair)
        args = [
            bigquery.ScalarQueryParameter(
                k, "INT64" if isinstance(v, int) else "STRING", v
            )
            for k, v in values.items()
        ]
        config = bigquery.QueryJobConfig(
            query_parameters=args,
            use_legacy_sql=False,
            labels={"trace": trace},
            dry_run=True,
            use_query_cache=False,
        )
        try:
            check = self.client.query(
                sql, job_config=config, timeout=10, retry=None, job_retry=None
            )
        except exceptions.BadRequest as exc:
            if any(e.get("reason") == "invalidQuery" for e in exc.errors):
                raise SyntaxFailure from None
            raise
        estimate = check.total_bytes_processed
        log("dry_run", estimated_bytes=estimate)
        if estimate is None or estimate > self.cap:
            raise BudgetExceeded
        config.dry_run = False
        config.use_query_cache = True
        config.maximum_bytes_billed = self.cap
        config.job_timeout_ms = 25000
        job = self.client.query(
            sql, job_config=config, timeout=10, retry=None, job_retry=None
        )
        log("submitted", job=job.job_id)
        try:
            rows = [
                dict(row) for row in job.result(timeout=30, retry=None, job_retry=None)
            ]
        except TimeoutError:
            job.cancel(timeout=3, retry=None)
            raise
        log("completed", billed_bytes=job.total_bytes_billed)
        return rows


class DemoRunner:
    def __init__(self):
        db = self.db = sqlite3.connect(":memory:")
        db.executescript("""
        CREATE TABLE users(id INTEGER, state TEXT, email TEXT, country TEXT);
        CREATE TABLE products(id INTEGER, category TEXT);
        CREATE TABLE orders(order_id INTEGER, user_id INTEGER, created_at TEXT, status TEXT);
        CREATE TABLE order_items(order_id INTEGER, user_id INTEGER, product_id INTEGER,
                                 sale_price REAL, status TEXT);
        INSERT INTO products VALUES(101,'Jeans'),(102,'Jeans'),(201,'Sweaters'),(999,'Restricted');
        """)
        for uid in range(1, 25):
            db.execute(
                "INSERT INTO users VALUES(?,?,?,'United States')",
                (uid, "California" if uid <= 12 else "Texas", "hidden@example.org"),
            )
            for month in range(1, 7):
                oid = 100 * uid + month
                db.execute(
                    "INSERT INTO orders VALUES(?,?,?,'Complete')",
                    (oid, uid, f"2025-{month:02}-01"),
                )
                for sku, price in [
                    (101 + uid % 2, 25 + uid + month * 2),
                    (201, 50),
                    (999, 9000),
                ]:
                    db.execute(
                        "INSERT INTO order_items VALUES(?,?,?,?,'Complete')",
                        (oid, uid, sku, price),
                    )
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")

    def run(self, plan, categories, trace, log, repair=False):
        sql, params = compile_query(plan, categories, demo=True, repair=repair)
        try:
            return [dict(row) for row in self.db.execute(sql, params)]
        except sqlite3.OperationalError as exc:
            raise SyntaxFailure from exc
