"""Build and query a versioned SQLite snapshot of the three retail CSV files."""

import calendar
import csv
import io
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from zipfile import ZipFile

HOUSEHOLDS = (
    'HSHD_NUM', 'L', 'AGE_RANGE', 'MARITAL', 'INCOME_RANGE', 'HOMEOWNER',
    'HSHD_COMPOSITION', 'HH_SIZE', 'CHILDREN',
)
PRODUCTS = ('PRODUCT_NUM', 'DEPARTMENT', 'COMMODITY', 'BRAND_TY', 'NATURAL_ORGANIC_FLAG')
TRANSACTIONS = (
    'BASKET_NUM', 'HSHD_NUM', 'PURCHASE_', 'PRODUCT_NUM', 'SPEND',
    'UNITS', 'STORE_R', 'WEEK_NUM', 'YEAR',
)
FILES = {'households': HOUSEHOLDS, 'products': PRODUCTS, 'transactions': TRANSACTIONS}
ALIASES = {
    'LOYALTY_FLAG': 'L', 'MARITAL_STATUS': 'MARITAL', 'HOMEOWNER_DESC': 'HOMEOWNER',
    'HSHD_SIZE': 'HH_SIZE', 'BRAND_TYPE': 'BRAND_TY', 'PURCHASE_DATE': 'PURCHASE_',
    'DATE': 'PURCHASE_', 'STORE_REGION': 'STORE_R',
}
NULL_MARKERS = {'', 'NULL', 'NA', 'N/A'}
SCHEMA = """
CREATE TABLE households (
    hshd_num INTEGER PRIMARY KEY, loyalty TEXT, age_range TEXT, marital TEXT,
    income_range TEXT, homeowner TEXT, hshd_composition TEXT, hh_size TEXT, children TEXT
);
CREATE TABLE products (
    product_num INTEGER PRIMARY KEY, department TEXT NOT NULL,
    commodity TEXT NOT NULL, brand TEXT, natural_organic_flag TEXT
);
CREATE TABLE transactions (
    line INTEGER PRIMARY KEY, basket_num INTEGER NOT NULL,
    hshd_num INTEGER NOT NULL REFERENCES households,
    date TEXT NOT NULL, product_num INTEGER NOT NULL REFERENCES products,
    spend_cents INTEGER NOT NULL, units INTEGER NOT NULL, store_region TEXT NOT NULL,
    week_num INTEGER NOT NULL, year INTEGER NOT NULL
);
CREATE TABLE load_summary (table_name TEXT PRIMARY KEY, source_rows INTEGER, kept_rows INTEGER);
"""
INDEXES = """
CREATE INDEX transaction_household ON transactions(hshd_num,basket_num,date,product_num);
CREATE INDEX transaction_date ON transactions(date,store_region);
"""
JOIN = """
FROM transactions AS t
JOIN households AS h USING(hshd_num)
JOIN products AS p USING(product_num)
"""


def connect(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


@lru_cache(maxsize=4096)
def purchase_date(value):
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return date.fromisoformat(value)
    return datetime.strptime(value, '%d-%b-%y').date()


def text_value(value):
    return None if value.upper() in NULL_MARKERS else value


def whole(value, unsigned=False):
    if not re.fullmatch(r'[+-]?\d{1,14}', value):
        raise ValueError(f'Expected a whole number, got {value!r}.')
    number = int(value)
    if unsigned and number < 0:
        raise ValueError(f'Expected a nonnegative identifier, got {value!r}.')
    return number


def amount(value):
    if not re.fullmatch(r'[+-]?(?:\d{1,10}(?:\.\d{0,2})?|\.\d{1,2})', value):
        raise ValueError(f'Expected a dollar amount, got {value!r}.')
    return int(Decimal(value) * 100)


def month_end(day):
    return day.month >= 8 and day.day > calendar.monthrange(day.year, day.month)[1] - 7


def normalize(table, row):
    if table == 'households':
        return (whole(row[0], True), *(text_value(v) for v in row[1:]))
    if table == 'products':
        return (whole(row[0], True), row[1] or 'UNSPECIFIED', row[2] or 'UNSPECIFIED',
                *(text_value(v) for v in row[3:]))
    day = purchase_date(row[2])
    year = whole(row[8], True)
    if year != day.year:
        raise ValueError(f'YEAR {year} differs from the purchase date.')
    if not month_end(day):
        return None
    return (whole(row[0], True), whole(row[1], True), day.isoformat(),
            whole(row[3], True), amount(row[4]), whole(row[5]),
            row[6] or 'UNSPECIFIED', whole(row[7], True), year)


def load_table(db, table, raw):
    expected = FILES[table]
    reader = csv.reader(io.TextIOWrapper(raw, encoding='utf-8-sig', newline=''), strict=True)
    source = kept = 0
    pending = []
    placeholders = ','.join('?' for _ in expected)
    columns = ','.join((
        'basket_num', 'hshd_num', 'date', 'product_num', 'spend_cents', 'units',
        'store_region', 'week_num', 'year'
    ))
    table_expression = f'{table} ({columns})' if table == 'transactions' else table
    insert = f'INSERT INTO {table_expression} VALUES ({placeholders})'

    def flush():
        try:
            db.executemany(insert, [row for _, row in pending])
        except sqlite3.IntegrityError:
            raise ValueError(
                f'{table.capitalize()}, lines {pending[0][0]}–{pending[-1][0]}: '
                'duplicate dimension ID or a transaction that references a missing household/product.'
            ) from None
        pending.clear()

    try:
        header = [value.strip().upper() for value in next(reader, [])]
        header = [ALIASES.get(value, value) for value in header]
        if sorted(header) != sorted(expected):
            raise ValueError('Expected columns ' + ', '.join(expected) + '.')
        positions = [header.index(column) for column in expected]
        for row in reader:
            if not row or not any(value.strip() for value in row):
                continue
            source += 1
            if len(row) != len(expected):
                raise ValueError(f'Expected {len(expected)} columns, found {len(row)}.')
            row = normalize(table, [row[index].strip() for index in positions])
            if row is not None:
                kept += 1
                pending.append((reader.line_num, row))
                if len(pending) == 1000:
                    flush()
        if pending:
            flush()
        if kept == 0:
            raise ValueError('No eligible rows. Transactions must fall in the last seven days of August–December.')
    except (UnicodeError, csv.Error, ValueError, InvalidOperation) as error:
        raise ValueError(f'{table.capitalize()} (CSV line {reader.line_num}): {error}') from None
    db.execute('INSERT INTO load_summary VALUES (?,?,?)', (table, source, kept))


def build(path, inputs):
    with closing(connect(path)) as db, db:
        db.executescript(SCHEMA)
        for table in FILES:
            load_table(db, table, inputs[table])
        db.executescript(INDEXES)


def seed(archive, output):
    output = Path(output)
    staging = output.with_suffix('.building')
    staging.unlink(missing_ok=True)
    try:
        with ZipFile(archive) as source:
            build(staging, {table: source.open(f'400_{table}.csv') for table in FILES})
        staging.replace(output)
    finally:
        staging.unlink(missing_ok=True)


def household(db, number, page=1):
    page_size = 50
    info = db.execute('SELECT * FROM households WHERE hshd_num = ?', (number,)).fetchone()
    count = db.execute(
        'SELECT COUNT(*) FROM transactions WHERE hshd_num = ?', (number,)
    ).fetchone()[0]
    page = min(page, max(1, (count + page_size - 1) // page_size))
    rows = db.execute(f"""
        SELECT t.hshd_num, t.basket_num, t.date, t.product_num, p.department, p.commodity,
               t.spend_cents, t.units, t.store_region, t.week_num, t.year,
               p.brand, p.natural_organic_flag, h.loyalty
        {JOIN}
        WHERE t.hshd_num = ?
        ORDER BY t.hshd_num, t.basket_num, t.date, t.product_num, p.department, p.commodity, t.line
        LIMIT ? OFFSET ?
    """, (number, page_size, (page - 1) * page_size)).fetchall()
    return dict(profile=dict(info) if info else None, total=count,
                page=page, page_size=page_size, rows=[dict(row) for row in rows])


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='Build the original retail dataset.')
    parser.add_argument('zip_file')
    parser.add_argument('output', nargs='?', default='baseline.sqlite')
    args = parser.parse_args()
    seed(args.zip_file, args.output)
    with connect(args.output) as database:
        for row in database.execute('SELECT * FROM load_summary'):
            print(f'{row["table_name"]}: {row["kept_rows"]:,} loaded from {row["source_rows"]:,}')
