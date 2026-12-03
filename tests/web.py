import importlib.util
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path


@unittest.skipUnless(importlib.util.find_spec('flask'), 'Flask não instalado')
class WebTests(unittest.TestCase):
    def setUp(self):
        from app import create_app
        from werkzeug.security import generate_password_hash

        self.temp = tempfile.TemporaryDirectory()
        folder = Path(self.temp.name)
        self.app = create_app({
            'TESTING': True,
            'DATABASE_URL': 'sqlite:///' + str(folder / 'test.db'),
            'UPLOAD_FOLDER': folder / 'uploads',
            'ADMIN_PASSWORD_HASH': generate_password_hash('teste-123'),
        })
        self.app.test_cli_runner().invoke(args=['init-db'])
        self.client = self.app.test_client()

    def tearDown(self):
        self.app.extensions['db_session'].kw['bind'].dispose()
        self.temp.cleanup()

    def csrf_token(self):
        with self.client.session_transaction() as session:
            return session['csrf']

    def test_catalog_and_admin_crud(self):
        self.assertEqual(self.client.get('/').status_code, 200)
        self.assertEqual(self.client.get('/produto/novo').status_code, 302)
        self.assertEqual(self.client.post('/login', data={}).status_code, 400)

        self.client.get('/login')
        response = self.client.post('/login', data={
            'csrf_token': self.csrf_token(),
            'password': 'teste-123',
        })
        self.assertEqual(response.status_code, 302)

        self.client.get('/produto/novo')
        response = self.client.post('/produto/novo', data={
            'csrf_token': self.csrf_token(),
            'name': 'Teclado',
            'price': '99.90',
            'stock': '3',
        })
        self.assertEqual(response.status_code, 302)
        product_url = response.location
        self.assertIn(b'Teclado', self.client.get(product_url).data)
        self.assertIn(b'Teclado', self.client.get('/?q=Teclado').data)
        self.assertEqual(self.client.get(product_url + '/editar').status_code, 200)

        response = self.client.post(product_url + '/editar', data={
            'csrf_token': self.csrf_token(),
            'name': 'Mouse',
            'price': '50',
            'stock': '4',
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn(b'Mouse', self.client.get(product_url).data)
        self.assertEqual(self.client.get(product_url + '/excluir').status_code, 200)
        self.assertEqual(self.client.post(product_url + '/excluir', data={
            'csrf_token': self.csrf_token(),
        }).status_code, 302)
        self.assertEqual(self.client.get(product_url).status_code, 404)

    def test_search_price_filters_and_security_headers(self):
        from models import Product

        DB = self.app.extensions['db_session']
        with DB.begin() as db:
            db.add_all([
                Product(
                    name='Smart TV', brand='Acme', category='Eletrônicos',
                    description='Tela grande', price=Decimal('150.00'), stock=2,
                ),
                Product(
                    name='Celular', brand='Marca B', category='Telefone',
                    price=Decimal('75.00'), stock=4,
                ),
            ])

        response = self.client.get('/?q=sma+tv&min_price=100&max_price=200')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Smart TV', response.data)
        self.assertNotIn(b'Celular', response.data)
        self.assertIn('X-Content-Type-Options', response.headers)
        self.assertEqual(response.headers['X-Frame-Options'], 'DENY')
        self.assertIn("frame-ancestors 'none'", response.headers['Content-Security-Policy'])

        response = self.client.get('/?min_price=80')
        self.assertIn(b'Smart TV', response.data)
        self.assertNotIn(b'Celular', response.data)

        response = self.client.get('/?q=acm')
        self.assertIn(b'Smart TV', response.data)
        self.assertNotIn(b'Celular', response.data)

        response = self.client.get('/?min_price=200&max_price=100')
        self.assertEqual(response.status_code, 400)
        self.assertIn('faixa de preços válida'.encode(), response.data)


if __name__ == '__main__':
    unittest.main()