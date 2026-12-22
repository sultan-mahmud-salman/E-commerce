import unittest
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.main import app
from app.security import get_db


class EcommerceApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        self.session_factory = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        Base.metadata.create_all(bind=self.engine)

        def override_get_db():
            db = self.session_factory()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.client.close()
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=self.engine)
        self.engine.dispose()

    def _register_and_login(self, email: str, role: str = "customer") -> str:
        response = self.client.post(
            "/register/",
            json={
                "name": "Test User",
                "email": email,
                "password": "Secure-test-password-123",
                "role": role,
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        response = self.client.post(
            "/login/",
            json={"email": email, "password": "Secure-test-password-123"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access"]

    def test_customer_can_buy_and_cancel_order(self) -> None:
        vendor_token = self._register_and_login("vendor@example.com", role="vendor")
        product_response = self.client.post(
            "/products/",
            headers={"Authorization": f"Bearer {vendor_token}"},
            json={
                "name": "Cotton T-shirt",
                "sku": "TSHIRT-001",
                "price": "25.00",
                "stock": 10,
            },
        )
        self.assertEqual(product_response.status_code, 201, product_response.text)
        product = product_response.json()

        customer_token = self._register_and_login("customer@example.com")
        headers = {"Authorization": f"Bearer {customer_token}"}
        cart_response = self.client.post(
            "/cart/items/",
            headers=headers,
            json={"product_id": product["id"], "quantity": 2},
        )
        self.assertEqual(cart_response.status_code, 201, cart_response.text)

        quote = self.client.post(
            "/checkout/quote/", headers=headers, json={"district": "Dhaka"}
        )
        self.assertEqual(quote.status_code, 200, quote.text)
        self.assertEqual(Decimal(quote.json()["total"]), Decimal("130.00"))

        order_response = self.client.post(
            "/orders/",
            headers=headers,
            json={
                "full_name": "Test User",
                "phone": "01700000000",
                "address": "1 Example Road",
                "district": "Dhaka",
            },
        )
        self.assertEqual(order_response.status_code, 201, order_response.text)
        order = order_response.json()
        self.assertEqual(order["items"][0]["quantity"], 2)
        self.assertEqual(self.client.get("/cart/", headers=headers).json()["items"], [])
        self.assertEqual(
            self.client.get(f"/products/{product['slug']}/").json()["stock"], 8
        )

        cancel_response = self.client.post(
            f"/orders/{order['id']}/cancel/", headers=headers
        )
        self.assertEqual(cancel_response.status_code, 200, cancel_response.text)
        self.assertEqual(
            self.client.get(f"/products/{product['slug']}/").json()["stock"], 10
        )

    def test_authentication_and_stock_validation(self) -> None:
        response = self.client.get("/cart/")
        self.assertEqual(response.status_code, 401)

        vendor_token = self._register_and_login("another-vendor@example.com", "vendor")
        product = self.client.post(
            "/products/",
            headers={"Authorization": f"Bearer {vendor_token}"},
            json={
                "name": "Limited item",
                "sku": "LIMITED-001",
                "price": "12.50",
                "stock": 1,
            },
        ).json()
        customer_token = self._register_and_login("another-customer@example.com")
        response = self.client.post(
            "/cart/items/",
            headers={"Authorization": f"Bearer {customer_token}"},
            json={"product_id": product["id"], "quantity": 2},
        )
        self.assertEqual(response.status_code, 409)

    def test_openapi_documents_the_implemented_api(self) -> None:
        response = self.client.get("/openapi.json")
        self.assertEqual(response.status_code, 200)
        schema = response.json()
        self.assertEqual(schema["info"]["title"], "E-commerce")
        self.assertIn("/orders/", schema["paths"])
        self.assertIn("/checkout/quote/", schema["paths"])
        self.assertIn("orders", schema["paths"]["/orders/"]["get"]["tags"])
        self.assertIn("checkout", schema["paths"]["/checkout/quote/"]["post"]["tags"])
        self.assertIn("products", schema["paths"]["/products/"]["get"]["tags"])


if __name__ == "__main__":
    unittest.main()
