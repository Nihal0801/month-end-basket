# Month-End Basket

A retail analytics app for the Intro to Cloud Computing final project. It analyzes the last seven calendar days of August through December in the course extract. The main question is which month-end shopping patterns are worth acting on.

## Project links

- [Deployed Month-End Basket](https://month-end-basket-913039570415.us-central1.run.app/)
- [Final project report](docs/Final_Project_Month_End_Basket_results.docx)
- [Application screenshots](docs/screenshots)
- [Original course dataset on Canvas](https://uc.instructure.com/courses/1873742/files/214274595?wrap=1)

Get the course archive from Canvas and run the setup below to build the SQLite
snapshot. The three CSVs in `examples/` use fictional data. Reviewer sign-in
details are shared privately with the team.

## Review the app

1. Sign in with the reviewer username, email and password provided separately.
2. Open **Overview**. Filter by year, region or department to update the four KPIs and both charts.
3. Open **Households** and select **Open household 10**. The course dataset has 137 joined transaction lines across three pages. Enter a different household number to search it.
4. In a local test instance, open **CSV upload**. Select the three files in `examples/` and load them. The confirmation shows four transaction rows read and three retained. Search for **900001** under **Latest CSV upload** to see two joined lines. Select **Course sample** to go back to the original.
5. Open **Basket pairs**, **Retention** and **Forecast**. Forecast includes a baseline toggle and a table of all held-out values.

The demonstration CSVs contain fictional rows. They exist to show validation and search after upload.

## Run locally

Use Python 3.12 or later. Put the Canvas download `The_Complete_Retail_Journey_Sample.zip` somewhere accessible and run the following from the source folder.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install Flask==3.1.3
python data.py '/path/to/The_Complete_Retail_Journey_Sample.zip'
export RETAIL_USERNAME=reviewer
export RETAIL_EMAIL=reviewer@example.com
export RETAIL_PASSWORD_HASH="$(python -c 'from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass("Local reviewer password: "), method="pbkdf2:sha256"))')"
python app.py
```

Open `http://127.0.0.1:8057`. To run the verification suite after building the original dataset, use `python tests/smoke.py`.

## Data and method

- `data.py` trims padded headers and values, standardizes identifiers and dates, stores money in integer cents and validates foreign keys. It keeps 84,609 of 922,008 original transaction lines. The 400 household and 67,284 product records are lookup tables.
- `analysis.py` computes net sales, basket pairs, retention flags and a held-out demand forecast. It identifies a basket by household, basket number and date. In retention, a visit is a distinct recorded household purchase date. The holiday model uses positive-unit lines in the FOOD department and trains on 2018 before testing on 2019.
- `holidays.csv` contains the dates used from the [U.S. Office of Personnel Management federal holiday calendar](https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/). Source retail data and definitions are in the [Canvas dataset](https://uc.instructure.com/courses/1873742/files/214274595?wrap=1) and [case study](https://uc.instructure.com/courses/1873742/files/214274727?wrap=1).

## Cloud architecture

Google Cloud Run serves the Flask app. Cloud Storage holds a private read-only course snapshot and the latest reviewer upload. SQLite queries a local copy. A newly validated snapshot replaces the version in Cloud Storage using a generation precondition, so a concurrent write cannot silently overwrite a newer object. The app uses Secret Manager and a dedicated service account with access confined to the project bucket and app secrets.

To deploy from an authenticated Google Cloud Shell, upload the source folder and the generated `baseline.sqlite`. Run `bash ops/deploy-gcp.sh PROJECT_ID /absolute/path/to/baseline.sqlite` from the source folder. The deployment script prints the HTTPS URL and the path of the private reviewer-access file. The service uses zero minimum instances and one maximum instance.
