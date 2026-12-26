from dataclasses import dataclass

import jwt
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jwt.exceptions import InvalidTokenError

from pwd_hashing import hash_password, verify_password
from token_generation import ALGORITHM, SECRET_KEY, create_access_token


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

ALLOWED_ROLES = {"admin", "user", "manager", "staff"}


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

@dataclass
class User:
    id: int
    email: str
    password_hash: str
    role: str = "user"
    is_active: bool = True


@dataclass
class Order:
    id: int
    user_id: int
    item: str
    amount: float


# ---------------------------------------------------------------------------
# Temporary in-memory stores (replace with database queries backed by models.sql)
# ---------------------------------------------------------------------------

FAKE_USERS_DB: list[User] = [
    User(
        id=1,
        email="admin@example.com",
        password_hash=hash_password("password123"),
        role="admin",
        is_active=True,
    ),
    User(
        id=2,
        email="manager@example.com",
        password_hash=hash_password("password123"),
        role="manager",
        is_active=True,
    ),
    User(
        id=3,
        email="user@example.com",
        password_hash=hash_password("password123"),
        role="user",
        is_active=True,
    ),
]

FAKE_ORDERS_DB: list[Order] = [
    Order(id=1, user_id=1, item="Laptop", amount=1200.00),
    Order(id=2, user_id=2, item="Monitor", amount=350.00),
    Order(id=3, user_id=3, item="Keyboard", amount=95.00),
]


# ---------------------------------------------------------------------------
# Data access helpers
# ---------------------------------------------------------------------------

def get_user_by_email(email: str) -> User | None:
    return next((u for u in FAKE_USERS_DB if u.email == email), None)


def get_user_by_id(user_id: int) -> User | None:
    return next((u for u in FAKE_USERS_DB if u.id == user_id), None)


def get_order_by_id(order_id: int) -> Order | None:
    return next((o for o in FAKE_ORDERS_DB if o.id == order_id), None)


# ---------------------------------------------------------------------------
# App & authentication setup
# ---------------------------------------------------------------------------

app = FastAPI(title="Authentication & Authorization API")

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


# ---------------------------------------------------------------------------
# Auth & authorization dependencies
# ---------------------------------------------------------------------------

async def get_current_user(token: str = Depends(oauth2_scheme)) -> User:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token",
                headers={"WWW-Authenticate": "Bearer"},
            )
    except InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = get_user_by_id(int(user_id))
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_roles(*allowed_roles: str):
    invalid_roles = set(allowed_roles) - ALLOWED_ROLES
    if invalid_roles:
        raise ValueError(f"Unknown roles: {sorted(invalid_roles)}")

    def role_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return current_user

    return role_checker


# ---------------------------------------------------------------------------
# Auth routes
# ---------------------------------------------------------------------------

@app.post("/auth/login")
async def login(form_data: OAuth2PasswordRequestForm = Depends()):
    user = get_user_by_email(form_data.username)
    if not user or not verify_password(form_data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive",
        )

    access_token = create_access_token(user.id, user.role)
    return {
        "access_token": access_token,
        "token_type": "bearer",
    }


# ---------------------------------------------------------------------------
# User routes
# ---------------------------------------------------------------------------

@app.get("/users/me")
async def get_profile(
    current_user: User = Depends(require_roles("admin", "user")),
):
    return {
        "id": current_user.id,
        "email": current_user.email,
        "role": current_user.role,
    }


# ---------------------------------------------------------------------------
# Admin routes
# ---------------------------------------------------------------------------

@app.get("/admin")
async def admin_only(current_user: User = Depends(require_roles("admin"))):
    return {
        "message": "Welcome admin! You have access to this restricted resource.",
    }


# ---------------------------------------------------------------------------
# Product routes (role-based access control)
# ---------------------------------------------------------------------------

@app.post("/products")
async def create_product(
    current_user: User = Depends(require_roles("admin", "manager")),
):
    return {"message": "Product created"}


@app.delete("/products/{product_id}")
async def delete_product(
    product_id: int,
    current_user: User = Depends(require_roles("admin")),
):
    return {
        "message": "Product deleted",
        "product_id": product_id,
    }


# ---------------------------------------------------------------------------
# Order routes (object-level authorization)
# ---------------------------------------------------------------------------

@app.get("/orders/{order_id}")
async def get_order(
    order_id: int,
    current_user: User = Depends(get_current_user),
):
    order = get_order_by_id(order_id)
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found",
        )

    if order.user_id != current_user.id and current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied",
        )

    return order
