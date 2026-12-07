"""Verify authentication, source counts, joins, analysis routes and atomic CSV replacement."""
import io
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from werkzeug.security import generate_password_hash

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import create_app


class RetailAppTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.client = create_app({
            'TESTING': True,
            'BASELINE_PATH': ROOT / 'baseline.sqlite',
            'ACTIVE_PATH': Path(self.temp.name) / 'active.sqlite',
            'REVIEW_EMAIL': 'test@example.com',
            'REVIEW_PASSWORD_HASH': generate_password_hash('fixture', method='pbkdf2:sha256'),
        }).test_client()

    def token(self):
        with self.client.session_transaction() as session:
            return session['csrf']

    def login(self):
        self.assertEqual(self.client.get('/api/dashboard').status_code, 401)
        self.assertEqual(self.client.get('/login').status_code, 200)
        fields = dict(csrf=self.token(), username='reviewer', email='test@example.com')
        wrong = self.client.post('/login', data={**fields, 'password': 'wrong'})
        self.assertIn(b'Check your username, email, and password.', wrong.data)
        right = self.client.post('/login', data={**fields, 'password': 'fixture'})
        self.assertEqual(right.location, '/')
        self.assertEqual(self.client.get('/').status_code, 200)
        self.headers = {'X-CSRF-Token': self.token()}

    @staticmethod
    def fixture(bad=False):
        files = {}
        for path in (ROOT / 'examples').glob('*.csv'):
            body = path.read_bytes()
            if bad and path.stem == 'transactions':
                body = body.replace(b'900101,4.20', b'900999,4.20')
            files[path.stem] = (io.BytesIO(body), path.name)
        return files

    def test_dashboard_households_and_analysis(self):
        self.login()
        result = self.client.get('/api/dashboard').json
        self.assertEqual(result['summary']['lines'], 84609)
        self.assertEqual(result['summary']['baskets'], 8238)
        filtered = self.client.get('/api/dashboard?year=2019&region=WEST&department=FOOD').json
        self.assertGreater(filtered['summary']['lines'], 0)
        self.assertEqual(len(filtered['departments']), 1)
        rows = []
        for page in range(1, 4):
            response = self.client.get(f'/api/households/10?page={page}').json
            self.assertEqual(response['profile']['hshd_num'], 10)
            self.assertEqual(response['total'], 137)
            rows.extend(response['rows'])
        order = ('hshd_num', 'basket_num', 'date', 'product_num', 'department', 'commodity')
        keys = [tuple(row[field] for field in order) for row in rows]
        self.assertEqual(len(keys), 137)
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(self.client.get('/api/households/999999').json['total'], 0)
        for topic in ('baskets', 'retention', 'forecast'):
            self.assertEqual(self.client.get('/api/analysis/' + topic).status_code, 200)
        forecast = self.client.get('/api/analysis/forecast').json
        self.assertEqual((forecast['training'], forecast['testing']), (34, 34))
        self.assertLess(forecast['base_mae'], forecast['holiday_mae'])

    def test_csv_upload_and_rejected_replacement(self):
        self.login()
        self.assertEqual(self.client.post('/api/upload', data=self.fixture()).status_code, 403)
        accepted = self.client.post('/api/upload', headers=self.headers, data=self.fixture())
        self.assertEqual(accepted.status_code, 201, accepted.json)
        self.assertEqual(accepted.json['summary'][-1]['kept_rows'], 3)
        result = self.client.get('/api/households/900001?dataset=upload').json
        self.assertEqual(result['total'], 2)
        self.assertEqual(result['rows'][0]['commodity'], 'DELI')
        rejected = self.client.post('/api/upload', headers=self.headers, data=self.fixture(bad=True))
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(self.client.get('/api/households/900001?dataset=upload').json, result)
        self.assertEqual(self.client.get('/api/households/10').json['total'], 137)
        self.assertEqual(self.client.post('/api/logout', headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get('/api/dashboard').status_code, 401)


if __name__ == '__main__':
    unittest.main(verbosity=2)
