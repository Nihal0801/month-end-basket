"""Retail measures used by the dashboard and the project report."""

import csv
from collections import Counter, defaultdict
from datetime import date
from itertools import combinations
from pathlib import Path
from statistics import mean

from data import JOIN

BASKET_KEY = "t.hshd_num || '/' || t.basket_num || '/' || t.date"
HOLIDAY_SOURCE = 'https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/'


def records(cursor):
    return [dict(row) for row in cursor]


def dashboard(db, year='', region='', department=''):
    clauses, values = [], []
    for column, value in (('t.year', year), ('t.store_region', region),
                          ('p.department', department)):
        if value != '':
            clauses.append(f'{column} = ?')
            values.append(value)
    where = 'WHERE ' + ' AND '.join(clauses) if clauses else ''
    summary = dict(db.execute(f"""
        SELECT COUNT(*) AS lines, COUNT(DISTINCT t.hshd_num) AS households,
               COUNT(DISTINCT {BASKET_KEY}) AS baskets, COUNT(DISTINCT t.date) AS days,
               COALESCE(SUM(t.spend_cents), 0) AS cents
        {JOIN} {where}
    """, values).fetchone())
    monthly = records(db.execute(f"""
        SELECT substr(t.date, 1, 7) AS month, SUM(t.spend_cents) AS cents,
               COUNT(DISTINCT t.date) AS days
        {JOIN} {where} GROUP BY month ORDER BY month
    """, values))
    departments = records(db.execute(f"""
        SELECT p.department AS label, SUM(t.spend_cents) AS cents
        {JOIN} {where} GROUP BY p.department ORDER BY cents DESC, label
    """, values))
    return dict(summary=summary, monthly=monthly, departments=departments)


def filters(db):
    columns = {'years': 't.year', 'regions': 't.store_region', 'departments': 'p.department'}
    return {
        key: [row[0] for row in db.execute(f'SELECT DISTINCT {column} {JOIN} ORDER BY 1')]
        for key, column in columns.items()
    }


def basket_analysis(db):
    by_basket = defaultdict(set)
    for row in db.execute(f"""
        SELECT DISTINCT t.hshd_num, t.basket_num, t.date, p.department, p.commodity
        {JOIN}
        WHERE t.units > 0 AND p.commodity NOT IN ('UNSPECIFIED', 'NULL', 'COUPON')
    """):
        by_basket[tuple(row)[:3]].add((row['commodity'], row['department']))
    categories, pairs = Counter(), Counter()
    for contents in by_basket.values():
        categories.update(contents)
        pairs.update(combinations(sorted(contents), 2))
    total = len(by_basket)
    minimum = max(5, round(total * .01))
    result = []
    for (first, second), count in pairs.items():
        if count < minimum:
            continue
        if categories[first] > categories[second]:
            first, second = second, first
        lift = count * total / (categories[first] * categories[second])
        result.append(dict(first=first[0], second=second[0], first_department=first[1],
                           second_department=second[1], baskets=count,
                           support=count / total, confidence=count / categories[first],
                           lift=lift))
    result.sort(key=lambda row: (-row['lift'], -row['baskets'], row['first'], row['second']))
    return dict(baskets=total, minimum=minimum, rules=[row for row in result if row['lift'] > 1][:12])


def churn_analysis(db):
    """Use a year-over-year drop in the number of sampled month-end visits."""
    years = [row[0] for row in db.execute('SELECT DISTINCT year FROM transactions ORDER BY year')]
    if len(years) < 2 or years[-1] - years[-2] != 1:
        return dict(evaluated=0, risks=[], months=[], recent_year=years[-1])
    prior, recent = years[-2:]
    months = [row[0] for row in db.execute("""
        SELECT substr(date, 6, 2) AS month FROM transactions
        WHERE year IN (?, ?) GROUP BY month HAVING COUNT(DISTINCT year) = 2 ORDER BY month
    """, (prior, recent))]
    if not months:
        return dict(evaluated=0, risks=[], months=[], recent_year=recent)
    placeholders = ','.join('?' for _ in months)
    by_household = defaultdict(dict)
    for row in db.execute(f"""
        SELECT hshd_num, year, COUNT(DISTINCT date) AS visits,
               SUM(spend_cents) AS cents
        FROM transactions
        WHERE year IN (?, ?) AND substr(date, 6, 2) IN ({placeholders})
        GROUP BY hshd_num, year
    """, (prior, recent, *months)):
        by_household[row['hshd_num']][row['year']] = (row['visits'], row['cents'])
    result, evaluated = [], 0
    for number, observation in by_household.items():
        before, cents_before = observation.get(prior, (0, 0))
        after, cents_after = observation.get(recent, (0, 0))
        if before >= 3:
            evaluated += 1
            if after * 2 <= before:
                result.append(dict(household=number, before=before, after=after,
                                   drop=(before - after) / before,
                                   cents_before=cents_before, cents_after=cents_after))
    result.sort(key=lambda row: (-row['drop'], -row['cents_before'], row['household']))
    return dict(evaluated=evaluated, risks=result, months=months, recent_year=recent)


def holiday_forecast(db):
    """Fit weekday means and one holiday adjustment using 2018 only."""
    with Path(__file__).with_name('holidays.csv').open(newline='') as calendar:
        holidays = [(date.fromisoformat(row['date']), row['holiday']) for row in csv.DictReader(calendar)]
    daily = []
    for row in db.execute(f"""
        SELECT t.date, SUM(CASE WHEN p.department = 'FOOD' AND t.units > 0
                    THEN t.units ELSE 0 END) AS units
        {JOIN} WHERE t.year IN (2018, 2019) GROUP BY t.date ORDER BY t.date
    """):
        day = date.fromisoformat(row['date'])
        nearest, name = min(holidays, key=lambda item: abs((day - item[0]).days))
        distance = (day - nearest).days
        daily.append(dict(day=row['date'], year=day.year, weekday=day.weekday(), units=row['units'],
                          holiday=name if abs(distance) <= 2 else '', distance=distance))
    train = [row for row in daily if row['year'] == 2018]
    test = [row for row in daily if row['year'] == 2019]
    nearby, other = ([row['units'] for row in daily if bool(row['holiday']) == flag]
                     for flag in (True, False))
    model = dict(source=HOLIDAY_SOURCE, training=len(train), testing=len(test),
                 nearby_count=len(nearby), other_count=len(other),
                 nearby_mean=mean(nearby) if nearby else None,
                 other_mean=mean(other) if other else None, predictions=[])
    plain_days = [row for row in train if not row['holiday']]
    holiday_days = [row for row in train if row['holiday']]
    if not plain_days or not holiday_days or not test or not any(row['units'] for row in daily):
        return model
    center = mean(row['units'] for row in train)
    training_by_day = defaultdict(list)
    for row in plain_days:
        training_by_day[row['weekday']].append(row['units'])
    plain_means = {day: mean(units) for day, units in training_by_day.items()}
    adjustment = mean(row['units'] - plain_means.get(row['weekday'], center) for row in holiday_days)
    baseline_by_day = defaultdict(list)
    for row in train:
        baseline_by_day[row['weekday']].append(row['units'])
    baseline_means = {day: mean(units) for day, units in baseline_by_day.items()}
    for row in test:
        base = baseline_means.get(row['weekday'], center)
        prediction = plain_means.get(row['weekday'], center) + (adjustment if row['holiday'] else 0)
        row.update(baseline=round(base), forecast=round(max(0, prediction)))
    model.update(predictions=test, adjustment=round(adjustment),
                 base_mae=mean(abs(row['units'] - row['baseline']) for row in test),
                 holiday_mae=mean(abs(row['units'] - row['forecast']) for row in test),
                 holiday_training=len(holiday_days))
    return model
