"""Authenticated coursework web app with transactional CSV snapshot replacement."""

import hmac
import io
import os
import secrets
from collections import defaultdict, deque
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic

from flask import Flask, abort, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from analysis import basket_analysis, churn_analysis, dashboard, filters, holiday_forecast
from data import FILES, build, connect, household

ROOT = Path(__file__).resolve().parent
MAX_UPLOAD = 24 * 1024 * 1024


class Snapshots:
    def __init__(self, baseline, active, bucket=None):
        self.baseline = Path(baseline)
        self.active = Path(active)
        self.lock = Lock()
        self.generations = {}
        self.bucket = None
        if bucket:
            from google.cloud import storage

            self.bucket = storage.Client().bucket(bucket)

    def refresh(self, name, destination):
        blob = self.bucket.get_blob(f'snapshots/{name}.sqlite', timeout=12)
        if blob is None:
            return None
        if self.generations.get(name) != blob.generation or not destination.is_file():
            with TemporaryDirectory(dir=destination.parent) as directory:
                staging = Path(directory) / 'download.sqlite'
                blob.download_to_filename(staging, if_generation_match=blob.generation, timeout=35)
                staging.replace(destination)
            self.generations[name] = blob.generation
        return destination

    def open(self, version):
        with self.lock:
            if self.bucket:
                baseline = self.refresh('baseline', self.baseline)
                active = self.refresh('active', self.active)
            else:
                baseline = self.baseline if self.baseline.is_file() else None
                active = self.active if self.active.is_file() else None
            path = active if version == 'upload' else baseline
            if path is None:
                abort(503, 'This dataset is not available yet.')
            return connect(path), active is not None

    def publish(self, path):
        with self.lock:
            if self.bucket:
                from google.api_core.exceptions import PreconditionFailed

                blob = self.bucket.blob('snapshots/active.sqlite')
                previous = self.bucket.get_blob(blob.name, timeout=12)
                try:
                    blob.upload_from_filename(path, content_type='application/vnd.sqlite3',
                                              if_generation_match=previous.generation if previous else 0,
                                              timeout=35)
                except PreconditionFailed:
                    abort(409, 'The active upload changed during this request. Please try again.')
                self.generations['active'] = blob.generation
            Path(path).replace(self.active)


def create_app(overrides=None):
    app = Flask(__name__)
    bucket = os.environ.get('RETAIL_BUCKET')
    working = Path('/tmp') if bucket else ROOT
    app.config.update(
        SECRET_KEY=os.environ.get('RETAIL_SECRET') or secrets.token_hex(32),
        REVIEW_USERNAME=os.environ.get('RETAIL_USERNAME', 'reviewer'),
        REVIEW_EMAIL=os.environ.get('RETAIL_EMAIL'),
        REVIEW_PASSWORD_HASH=os.environ.get('RETAIL_PASSWORD_HASH'),
        STORE_BUCKET=bucket,
        BASELINE_PATH=working / 'baseline.sqlite',
        ACTIVE_PATH=working / 'active.sqlite',
        MAX_CONTENT_LENGTH=MAX_UPLOAD,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=bool(bucket),
        SESSION_COOKIE_SAMESITE='Lax',
        PERMANENT_SESSION_LIFETIME=14400,
    )
    if overrides:
        app.config.update(overrides)
    snapshots = Snapshots(app.config['BASELINE_PATH'], app.config['ACTIVE_PATH'],
                          app.config['STORE_BUCKET'])
    attempts = defaultdict(deque)
    attempts_lock = Lock()

    def csrf_token():
        if 'csrf' not in session:
            session['csrf'] = secrets.token_urlsafe(24)
        return session['csrf']

    def signed_in():
        return session.get('signed_in', False)

    @app.before_request
    def restrict_requests():
        if request.endpoint in {'login', 'static'}:
            return
        if not signed_in():
            if request.path.startswith('/api/'):
                abort(401, 'Sign in to continue.')
            return redirect(url_for('login'))
        if request.method == 'POST' and not hmac.compare_digest(
            csrf_token(), request.headers.get('X-CSRF-Token', '')
        ):
            abort(403, 'Refresh the page and try again.')

    @app.after_request
    def security_headers(response):
        if request.endpoint != 'static':
            response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        return response

    @app.errorhandler(400)
    @app.errorhandler(401)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(409)
    @app.errorhandler(413)
    @app.errorhandler(503)
    def request_error(error):
        if request.path.startswith('/api/'):
            message = 'The three CSV files must fit within 24 MB combined.' if error.code == 413 else error.description
            return jsonify(error=message), error.code
        return error

    @app.route('/login', methods=['GET', 'POST'])
    def login():
        if signed_in():
            return redirect('/')
        error = None
        status = 200
        if request.method == 'POST':
            if not hmac.compare_digest(csrf_token(), request.form.get('csrf', '')):
                abort(403, 'Refresh the page and try again.')
            key = request.remote_addr or 'visitor'
            now = monotonic()
            with attempts_lock:
                for address in list(attempts):
                    queue = attempts[address]
                    while queue and queue[0] < now - 300:
                        queue.popleft()
                    if not queue:
                        del attempts[address]
                queue = attempts[key]
                if len(queue) >= 12:
                    return render_template('login.html', token=csrf_token(),
                                           error='Too many attempts. Try again in five minutes.'), 429
                queue.append(now)
            username = request.form.get('username', '').strip()
            email = request.form.get('email', '').strip().lower()
            password = request.form.get('password', '')
            expected_email = app.config['REVIEW_EMAIL']
            password_hash = app.config['REVIEW_PASSWORD_HASH']
            if not password_hash or not expected_email:
                error = 'Reviewer access still needs to be configured.'
                status = 503
            else:
                username_ok = hmac.compare_digest(username.encode(), app.config['REVIEW_USERNAME'].encode())
                email_ok = hmac.compare_digest(email.encode(), expected_email.lower().encode())
                password_ok = len(password) <= 256 and check_password_hash(password_hash, password)
                if username_ok and email_ok and password_ok:
                    session.clear()
                    session.permanent = True
                    session['signed_in'] = True
                    with attempts_lock:
                        attempts.pop(key, None)
                    return redirect('/')
                error = 'Check your username, email, and password.'
        return render_template('login.html', token=csrf_token(), error=error), status

    @app.get('/')
    @app.get('/households')
    @app.get('/households/<int:number>')
    @app.get('/baskets')
    @app.get('/retention')
    @app.get('/forecast')
    @app.get('/upload')
    def page(number=None):
        return render_template('index.html', token=csrf_token(), number=number)

    @app.post('/api/logout')
    def logout():
        session.clear()
        return jsonify(ok=True)

    def selection():
        version = request.args.get('dataset', 'course')
        if version not in {'course', 'upload'}:
            abort(400, 'Choose an available dataset.')
        return snapshots.open(version)

    @app.get('/api/dashboard')
    def overview():
        db, has_upload = selection()
        year = request.args.get('year', '', type=str)
        region = request.args.get('region', '', type=str)
        department = request.args.get('department', '', type=str)
        with closing(db):
            result = dashboard(db, year, region, department)
            result.update(options=filters(db), has_upload=has_upload)
        return jsonify(result)

    @app.get('/api/households/<int:number>')
    def lookup(number):
        if number >= 10 ** 14:
            abort(400, 'Enter a household number with up to 14 digits.')
        db, has_upload = selection()
        with closing(db):
            result = household(db, number, max(1, request.args.get('page', 1, type=int)))
        return jsonify(**result, has_upload=has_upload)

    @app.get('/api/analysis/<topic>')
    def analyze(topic):
        methods = {'baskets': basket_analysis, 'retention': churn_analysis, 'forecast': holiday_forecast}
        if topic not in methods:
            abort(404)
        db, has_upload = selection()
        with closing(db):
            return jsonify(**methods[topic](db), has_upload=has_upload)

    @app.get('/api/datasets')
    def datasets():
        db, has_upload = snapshots.open('course')
        db.close()
        return jsonify(has_upload=has_upload)

    @app.post('/api/upload')
    def upload():
        files = {name: request.files.get(name) for name in FILES}
        if any(item is None or not (item.filename or '').lower().endswith('.csv') for item in files.values()):
            abort(400, 'Select a .csv file for households, products, and transactions.')
        with TemporaryDirectory(dir=snapshots.active.parent) as directory:
            staging = Path(directory) / 'upload.sqlite'
            try:
                build(staging, {name: io.BytesIO(item.stream.read()) for name, item in files.items()})
            except ValueError as error:
                abort(400, str(error))
            with closing(connect(staging)) as db:
                summary = [dict(row) for row in db.execute('SELECT * FROM load_summary')]
            snapshots.publish(staging)
            return jsonify(summary=summary), 201

    return app


if __name__ == '__main__':
    create_app().run(host='127.0.0.1', port=int(os.environ.get('PORT', '8057')))
