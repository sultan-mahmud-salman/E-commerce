# Sleeknit E-commerce API

A runnable FastAPI backend for the core e-commerce workflow. The interactive API
documentation is generated from the implemented routes at `/docs`; `/redoc` and
`/openapi.json` are also available.

## Run locally

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000/docs`. SQLite data is stored in `store.db`.
Set `DATABASE_URL` to use another SQLAlchemy database URL. Set `SECRET_KEY` to a
long, random value before deploying; configure comma-separated `ADMIN_EMAILS`
before registering admin accounts.

New users can register as `customer` or `vendor`. Vendors can publish products.
Configured admin accounts can create product categories. Customers can browse
products, manage carts and addresses, request a checkout quote, place or cancel
pending orders, and maintain wishlists and reviews.

The reference Swagger file describes a larger API than this starter currently
implements. In particular, payment-provider integrations, OTP/password-reset
flows, shipment/courier operations, and most admin/vendor management endpoints
are not implemented yet; the generated `/docs` page intentionally lists only
working endpoints.

## Run tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
