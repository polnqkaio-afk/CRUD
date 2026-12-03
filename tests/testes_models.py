import unittest
from decimal import Decimal
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from models import Base, Product
from validation import validate_product


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)

    def test_crud(self):
        with Session(self.engine) as db:
            product = Product(name='Teclado', price=Decimal('99.90'), stock=2)
            db.add(product)
            db.commit()
            key = product.id
            self.assertEqual(db.get(Product, key).price, Decimal('99.90'))
            product.stock = 5
            db.commit()
            self.assertEqual(db.get(Product, key).stock, 5)
            db.delete(product)
            db.commit()
            self.assertIsNone(db.get(Product, key))

    def test_constraint(self):
        with Session(self.engine) as db:
            db.add(Product(name='Teste', price=Decimal('-1'), stock=0))
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()

    def test_validation(self):
        data = validate_product({'name':' Teclado ', 'price':'99,90', 'stock':'2', 'rating':'4.5'})
        self.assertEqual(data['price'], Decimal('99.90'))
        self.assertEqual(data['name'], 'Teclado')
        for invalid in ({'price':'NaN'}, {'price':'-1'}, {'price':'1.234'}, {'stock':'-1'}, {'stock':'1.5'}, {'rating':'6'}, {'name':' '}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_product({'name':'Teclado','price':'10','stock':'2'} | invalid)


if __name__ == '__main__':
    unittest.main()