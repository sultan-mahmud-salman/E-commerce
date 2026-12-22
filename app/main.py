import os
import re
import secrets
from decimal import Decimal

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.database import Base, engine
from app.models import (
    Address,
    CartItem,
    Category,
    Order,
    OrderItem,
    Product,
    Review,
    User,
    WishlistItem,
)
from app.schemas import (
    AddressCreate,
    AddressOut,
    CartItemCreate,
    CartItemUpdate,
    CategoryCreate,
    CategoryOut,
    CheckoutInput,
    LoginInput,
    OrderCreate,
    OrderOut,
    ProductCreate,
    ProductOut,
    ProfileUpdate,
    RefreshInput,
    ReviewCreate,
    ReviewOut,
    TokenPair,
    UserCreate,
    UserOut,
)
from app.security import (
    create_token,
    decode_token,
    get_current_user,
    get_db,
    hash_password,
    require_roles,
    verify_password,
)


Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Sleeknit E-commerce API",
    version="1.0.0",
    description=(
        "E-commerce API for customer accounts, catalog, carts, checkout, orders, "
        "addresses, wishlists, and reviews. Explore endpoints and schemas below."
    ),
    openapi_tags=[
        {"name": "auth", "description": "Register, sign in, sign out, and refresh access tokens."},
        {"name": "users", "description": "View and update the signed-in customer profile."},
        {"name": "categories", "description": "Browse product categories and create categories as an admin."},
        {"name": "products", "description": "Browse the catalog, search products, and publish vendor products."},
        {"name": "cart", "description": "View and manage the signed-in customer's shopping cart."},
        {"name": "addresses", "description": "Manage saved delivery addresses."},
        {"name": "checkout", "description": "Review cart totals and delivery costs before placing an order."},
        {"name": "orders", "description": "Place, view, track, and cancel customer orders."},
        {"name": "wishlist", "description": "Manage products saved to the customer's wishlist."},
        {"name": "reviews", "description": "Read product reviews and review previously purchased products."},
        {"name": "delivery", "description": "View delivery pricing and courier options."},
        {"name": "system", "description": "Service health and the OpenAPI schema."},
    ],
)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or secrets.token_hex(4)


def _tokens(user_id: int) -> TokenPair:
    return TokenPair(
        access=create_token(user_id, "access", 15 * 60),
        refresh=create_token(user_id, "refresh", 7 * 24 * 60 * 60),
    )


def _get_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None or not product.is_active:
        raise HTTPException(status_code=404, detail="Product not found")
    return product


def _cart_rows(db: Session, user_id: int) -> list[CartItem]:
    return list(
        db.scalars(
            select(CartItem)
            .options(selectinload(CartItem.product))
            .where(CartItem.user_id == user_id)
            .order_by(CartItem.id)
        )
    )


def _cart_response(items: list[CartItem]) -> dict:
    rows = [
        {
            "id": item.id,
            "product": item.product_id,
            "product_name": item.product.name,
            "quantity": item.quantity,
            "unit_price": item.product.price,
            "subtotal": item.product.price * item.quantity,
            "stock": item.product.stock,
        }
        for item in items
    ]
    return {
        "items": rows,
        "total": sum((row["subtotal"] for row in rows), Decimal("0.00")),
    }


def _quote(db: Session, user_id: int, district: str) -> dict:
    items = _cart_rows(db, user_id)
    if not items:
        raise HTTPException(status_code=400, detail="Your cart is empty")
    for item in items:
        if item.quantity > item.product.stock:
            raise HTTPException(
                status_code=409,
                detail=f"Not enough stock for {item.product.name}",
            )
    subtotal = sum(
        (item.product.price * item.quantity for item in items), Decimal("0.00")
    )
    delivery_fee = (
        Decimal("0.00")
        if subtotal >= Decimal("3000.00")
        else Decimal("80.00")
        if district.strip().lower() == "dhaka"
        else Decimal("130.00")
    )
    return {
        "subtotal": subtotal,
        "discount_amount": Decimal("0.00"),
        "delivery_fee": delivery_fee,
        "total": subtotal + delivery_fee,
        "items": _cart_response(items)["items"],
    }


@app.get("/health/")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def api_home() -> RedirectResponse:
    return RedirectResponse(url="/docs")


@app.post("/register/", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(payload: UserCreate, db: Session = Depends(get_db)) -> User:
    email = str(payload.email).lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="Email is already registered")
    if payload.username and db.scalar(
        select(User).where(User.username == payload.username)
    ):
        raise HTTPException(status_code=409, detail="Username is already taken")
    if payload.role not in {"customer", "vendor"}:
        raise HTTPException(status_code=422, detail="Role must be customer or vendor")

    admin_emails = {
        value.strip().lower()
        for value in os.getenv("ADMIN_EMAILS", "").split(",")
        if value.strip()
    }
    role = "admin" if email in admin_emails else payload.role
    user = User(
        email=email,
        username=payload.username,
        name=payload.name,
        phone=payload.phone,
        password_hash=hash_password(payload.password),
        role=role,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@app.post("/login/", response_model=TokenPair)
def login(payload: LoginInput, db: Session = Depends(get_db)) -> TokenPair:
    user = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return _tokens(user.id)


@app.post("/token/refresh/", response_model=TokenPair)
def refresh_token(payload: RefreshInput, db: Session = Depends(get_db)) -> TokenPair:
    user_id = decode_token(payload.refresh, "refresh")
    if db.get(User, user_id) is None:
        raise HTTPException(status_code=401, detail="User no longer exists")
    return _tokens(user_id)


@app.post("/logout/")
def logout(_: User = Depends(get_current_user)) -> dict[str, str]:
    return {"detail": "Logged out. Remove the access and refresh tokens on the client."}


@app.get("/profile/", response_model=UserOut)
def get_profile(user: User = Depends(get_current_user)) -> User:
    return user


@app.patch("/profile/", response_model=UserOut)
def update_profile(
    payload: ProfileUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> User:
    if payload.username and payload.username != user.username:
        if db.scalar(select(User).where(User.username == payload.username)):
            raise HTTPException(status_code=409, detail="Username is already taken")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(user, field, value)
    db.commit()
    db.refresh(user)
    return user


@app.get("/categories/", response_model=list[CategoryOut])
def list_categories(db: Session = Depends(get_db)) -> list[Category]:
    return list(
        db.scalars(
            select(Category).where(Category.is_active.is_(True)).order_by(Category.name)
        )
    )


@app.post(
    "/categories/",
    response_model=CategoryOut,
    status_code=status.HTTP_201_CREATED,
)
def create_category(
    payload: CategoryCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("admin")),
) -> Category:
    slug = _slugify(payload.slug or payload.name)
    if db.scalar(select(Category).where(Category.slug == slug)):
        raise HTTPException(status_code=409, detail="Category slug already exists")
    category = Category(name=payload.name, slug=slug)
    db.add(category)
    db.commit()
    db.refresh(category)
    return category


@app.get("/categories/{slug}/", response_model=CategoryOut)
def get_category(slug: str, db: Session = Depends(get_db)) -> Category:
    category = db.scalar(
        select(Category).where(Category.slug == slug, Category.is_active.is_(True))
    )
    if category is None:
        raise HTTPException(status_code=404, detail="Category not found")
    return category


@app.get("/products/", response_model=list[ProductOut])
def list_products(
    q: str | None = None,
    category: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[Product]:
    query = select(Product).where(
        Product.is_active.is_(True), Product.status == "active"
    )
    if q:
        query = query.where(Product.name.ilike(f"%{q.strip()}%"))
    if category:
        query = query.join(Product.category).where(Category.slug == category)
    return list(
        db.scalars(
            query.order_by(Product.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )


@app.post("/products/", response_model=ProductOut, status_code=201)
def create_product(
    payload: ProductCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("vendor", "admin")),
) -> Product:
    if db.scalar(select(Product).where(Product.sku == payload.sku)):
        raise HTTPException(status_code=409, detail="SKU already exists")
    if payload.category_id is not None and db.get(Category, payload.category_id) is None:
        raise HTTPException(status_code=404, detail="Category not found")
    slug = _slugify(payload.name)
    if db.scalar(select(Product).where(Product.slug == slug)):
        slug = f"{slug}-{secrets.token_hex(3)}"
    product = Product(
        owner_id=user.id,
        category_id=payload.category_id,
        name=payload.name,
        slug=slug,
        brand=payload.brand,
        sku=payload.sku,
        description=payload.description,
        price=payload.price,
        stock=payload.stock,
        status="active",
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return product


@app.get("/products/new-arrivals/", response_model=list[ProductOut])
def new_arrivals(db: Session = Depends(get_db)) -> list[Product]:
    return list(
        db.scalars(
            select(Product)
            .where(Product.is_active.is_(True), Product.status == "active")
            .order_by(Product.created_at.desc())
            .limit(12)
        )
    )


@app.get("/products/best-sellers/", response_model=list[ProductOut])
def best_sellers(db: Session = Depends(get_db)) -> list[Product]:
    return list_products(db=db, page=1, page_size=12)


@app.get("/products/flash-sale/", response_model=list[ProductOut])
def flash_sale(db: Session = Depends(get_db)) -> list[Product]:
    return list_products(db=db, page=1, page_size=12)


@app.get("/products/facets/")
def product_facets(db: Session = Depends(get_db)) -> dict:
    categories = list_categories(db)
    return {
        "categories": categories,
        "price_min": db.scalar(select(func.min(Product.price))),
        "price_max": db.scalar(select(func.max(Product.price))),
    }


@app.get("/products/{slug}/", response_model=ProductOut)
def get_product(slug: str, db: Session = Depends(get_db)) -> Product:
    product = db.scalar(
        select(Product).where(
            Product.slug == slug,
            Product.is_active.is_(True),
            Product.status == "active",
        )
    )
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return product


@app.get("/products/{slug}/rating-summary/")
def rating_summary(slug: str, db: Session = Depends(get_db)) -> dict:
    product = db.scalar(select(Product).where(Product.slug == slug))
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    average, count = db.execute(
        select(func.avg(Review.rating), func.count(Review.id)).where(
            Review.product_id == product.id, Review.status == "approved"
        )
    ).one()
    return {"product": product.id, "average": average or 0, "count": count}


@app.get("/cart/")
def get_cart(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> dict:
    return _cart_response(_cart_rows(db, user.id))


@app.get("/cart/items/")
def list_cart_items(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict]:
    return _cart_response(_cart_rows(db, user.id))["items"]


@app.post("/cart/items/", status_code=201)
def add_cart_item(
    payload: CartItemCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    product = _get_product(db, payload.product_id)
    item = db.scalar(
        select(CartItem).where(
            CartItem.user_id == user.id, CartItem.product_id == product.id
        )
    )
    quantity = payload.quantity + (item.quantity if item else 0)
    if quantity > product.stock:
        raise HTTPException(status_code=409, detail="Requested quantity is unavailable")
    if item is None:
        item = CartItem(user_id=user.id, product_id=product.id, quantity=quantity)
        db.add(item)
    else:
        item.quantity = quantity
    db.commit()
    db.refresh(item)
    return _cart_response([item])["items"][0]


@app.patch("/cart/items/{item_id}/")
def update_cart_item(
    item_id: int,
    payload: CartItemUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    item = db.scalar(
        select(CartItem)
        .options(selectinload(CartItem.product))
        .where(CartItem.id == item_id, CartItem.user_id == user.id)
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Cart item not found")
    if payload.quantity > item.product.stock:
        raise HTTPException(status_code=409, detail="Requested quantity is unavailable")
    item.quantity = payload.quantity
    db.commit()
    db.refresh(item)
    return _cart_response([item])["items"][0]


@app.delete("/cart/items/{item_id}/", status_code=204)
def delete_cart_item(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    item = db.scalar(
        select(CartItem).where(
            CartItem.id == item_id, CartItem.user_id == user.id
        )
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Cart item not found")
    db.delete(item)
    db.commit()


@app.get("/addresses/", response_model=list[AddressOut])
def list_addresses(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[Address]:
    return list(
        db.scalars(
            select(Address)
            .where(Address.user_id == user.id)
            .order_by(Address.is_default.desc(), Address.id)
        )
    )


@app.post("/addresses/", response_model=AddressOut, status_code=201)
def create_address(
    payload: AddressCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Address:
    if payload.is_default:
        db.query(Address).filter(Address.user_id == user.id).update(
            {Address.is_default: False}
        )
    address = Address(user_id=user.id, **payload.model_dump())
    db.add(address)
    db.commit()
    db.refresh(address)
    return address


@app.delete("/addresses/{address_id}/", status_code=204)
def delete_address(
    address_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    address = db.scalar(
        select(Address).where(Address.id == address_id, Address.user_id == user.id)
    )
    if address is None:
        raise HTTPException(status_code=404, detail="Address not found")
    db.delete(address)
    db.commit()


@app.post("/checkout/quote/")
def checkout_quote(
    payload: CheckoutInput,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    return _quote(db, user.id, payload.district)


@app.get("/orders/", response_model=list[OrderOut])
def list_orders(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[Order]:
    return list(
        db.scalars(
            select(Order)
            .options(selectinload(Order.items))
            .where(Order.user_id == user.id)
            .order_by(Order.created_at.desc())
        )
    )


@app.post("/orders/", response_model=OrderOut, status_code=201)
def create_order(
    payload: OrderCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Order:
    cart_items = _cart_rows(db, user.id)
    quote = _quote(db, user.id, payload.district)
    order = Order(
        order_number=f"SK-{secrets.token_hex(5).upper()}",
        user_id=user.id,
        full_name=payload.full_name,
        phone=payload.phone,
        address=payload.address,
        district=payload.district,
        subtotal=quote["subtotal"],
        delivery_fee=quote["delivery_fee"],
        total_amount=quote["total"],
        status="pending",
    )
    db.add(order)
    for item in cart_items:
        if item.quantity > item.product.stock:
            raise HTTPException(
                status_code=409,
                detail=f"Not enough stock for {item.product.name}",
            )
        order.items.append(
            OrderItem(
                product_id=item.product_id,
                product_name=item.product.name,
                price=item.product.price,
                quantity=item.quantity,
            )
        )
        item.product.stock -= item.quantity
        db.delete(item)
    db.commit()
    db.refresh(order)
    return order


@app.get("/orders/track/")
def track_order(
    order_number: str = Query(min_length=1),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    order = db.scalar(
        select(Order).where(
            Order.order_number == order_number, Order.user_id == user.id
        )
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return {"order_number": order.order_number, "status": order.status}


@app.post("/orders/{order_id}/cancel/")
def cancel_order(
    order_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id, Order.user_id == user.id)
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status != "pending":
        raise HTTPException(status_code=409, detail="Only pending orders can be cancelled")
    for item in order.items:
        product = db.get(Product, item.product_id)
        if product is not None:
            product.stock += item.quantity
    order.status = "cancelled"
    db.commit()
    return {"order_number": order.order_number, "status": order.status}


@app.get("/wishlist/")
def list_wishlist(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict]:
    items = db.scalars(
        select(WishlistItem)
        .options(selectinload(WishlistItem.product))
        .where(WishlistItem.user_id == user.id)
    )
    return [
        {
            "id": item.id,
            "product": item.product_id,
            "product_name": item.product.name,
            "price": item.product.price,
            "in_stock": item.product.stock > 0,
        }
        for item in items
    ]


@app.post("/wishlist/", status_code=201)
def add_wishlist_item(
    product_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    product = _get_product(db, product_id)
    existing = db.scalar(
        select(WishlistItem).where(
            WishlistItem.user_id == user.id,
            WishlistItem.product_id == product.id,
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Product is already wishlisted")
    item = WishlistItem(user_id=user.id, product_id=product.id)
    db.add(item)
    db.commit()
    db.refresh(item)
    return {
        "id": item.id,
        "product": product.id,
        "product_name": product.name,
        "price": product.price,
        "in_stock": product.stock > 0,
    }


@app.delete("/wishlist/{item_id}/", status_code=204)
def delete_wishlist_item(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    item = db.scalar(
        select(WishlistItem).where(
            WishlistItem.id == item_id, WishlistItem.user_id == user.id
        )
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Wishlist item not found")
    db.delete(item)
    db.commit()


@app.get("/reviews/", response_model=list[ReviewOut])
def list_reviews(
    product_id: int | None = None, db: Session = Depends(get_db)
) -> list[Review]:
    query = select(Review).where(Review.status == "approved")
    if product_id is not None:
        query = query.where(Review.product_id == product_id)
    return list(db.scalars(query.order_by(Review.created_at.desc()).limit(100)))


@app.post("/reviews/", response_model=ReviewOut, status_code=201)
def create_review(
    payload: ReviewCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Review:
    _get_product(db, payload.product_id)
    purchased = db.scalar(
        select(OrderItem.id)
        .join(Order)
        .where(
            Order.user_id == user.id,
            OrderItem.product_id == payload.product_id,
            Order.status != "cancelled",
        )
    )
    if purchased is None:
        raise HTTPException(status_code=403, detail="Only customers can review purchased products")
    if db.scalar(
        select(Review).where(
            Review.user_id == user.id, Review.product_id == payload.product_id
        )
    ):
        raise HTTPException(status_code=409, detail="You have already reviewed this product")
    review = Review(
        user_id=user.id,
        product_id=payload.product_id,
        rating=payload.rating,
        comment=payload.comment,
    )
    db.add(review)
    db.commit()
    db.refresh(review)
    return review


@app.get("/delivery/charges/")
def delivery_charges() -> dict:
    return {"inside_dhaka": 80, "outside_dhaka": 130, "free_delivery_minimum": 3000}


@app.get("/delivery/couriers/")
def delivery_couriers() -> list[dict]:
    return [{"code": "standard", "name": "Standard delivery", "available": True}]


_route_tag_prefixes = (
    ("/register/", "auth"),
    ("/login/", "auth"),
    ("/token/", "auth"),
    ("/logout/", "auth"),
    ("/profile/", "users"),
    ("/categories/", "categories"),
    ("/products/", "products"),
    ("/cart/", "cart"),
    ("/addresses/", "addresses"),
    ("/checkout/", "checkout"),
    ("/orders/", "orders"),
    ("/wishlist/", "wishlist"),
    ("/reviews/", "reviews"),
    ("/delivery/", "delivery"),
    ("/health/", "system"),
    ("/schema/", "system"),
)

for route in app.routes:
    if not getattr(route, "include_in_schema", False):
        continue
    for prefix, tag in _route_tag_prefixes:
        if route.path.startswith(prefix):
            route.tags = [tag]
            break


@app.get("/schema/", tags=["system"])
def schema_redirect() -> dict:
    return app.openapi()
