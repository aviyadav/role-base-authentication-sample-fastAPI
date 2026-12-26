# Authentication and Authorization in a Backend API

A FastAPI example demonstrating:

- **Password hashing** with Argon2 (`pwdlib[argon2]`)
- **JWT authentication** (`HS256` access tokens with `sub`, `role`, `iat`, `exp`)
- **Role-Based Access Control (RBAC)** via a reusable `require_roles(...)` dependency validated against `ALLOWED_ROLES`
- **Object-level authorization** (users can only view their own orders unless they are an `admin`)

## Project Structure

| File | Purpose |
| :--- | :--- |
| `app.py` | FastAPI app, in-memory demo stores, auth dependencies, and API routes |
| `pwd_hashing.py` | `hash_password` and `verify_password` helpers using `pwdlib` (Argon2) |
| `token_generation.py` | JWT creation/decoding using `HS256` and `JWT_SECRET_KEY` |
| `models.sql` | Reference SQL schema for the `users` table |
| `pyproject.toml` | Project dependencies managed by `uv` |

## Getting Started

### 1. Generate a signing secret (≥ 32 bytes for HS256)

RFC 7518 Section 3.2 requires a secret key of at least 32 bytes (256 bits) for `HS256`. Generate one with:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Save the generated value in `JWT_SECRET_KEY` so tokens stay valid across server restarts.

### 2. Run the API server

```bash
JWT_SECRET_KEY="<your-64-char-hex-secret>" uv run uvicorn app:app --port 8090
```

Interactive OpenAPI docs are available at `http://127.0.0.1:8090/docs`.

> **Note:** If `JWT_SECRET_KEY` is omitted, `token_generation.py` falls back to generating a random key on startup, which invalidates previously issued tokens whenever the server restarts.

## Seeded Demo Data

### Users (password for all: `password123`)

| ID | Email | Role |
| :--- | :--- | :--- |
| `1` | `admin@example.com` | `admin` |
| `2` | `manager@example.com` | `manager` |
| `3` | `user@example.com` | `user` |

### Orders

| Order ID | Owner (`user_id`) | Item | Amount |
| :--- | :--- | :--- | :--- |
| `1` | `1` (`admin`) | Laptop | `1200.00` |
| `2` | `2` (`manager`) | Monitor | `350.00` |
| `3` | `3` (`user`) | Keyboard | `95.00` |

## API Endpoints & Authorization Matrix

| Method | Path | Authorization | Notes |
| :--- | :--- | :--- | :--- |
| `POST` | `/auth/login` | Public | OAuth2 form data (`username` = email, `password`) |
| `GET` | `/users/me` | `admin`, `user` | Returns the authenticated user's profile |
| `GET` | `/admin` | `admin` | Admin-only endpoint |
| `POST` | `/products` | `admin`, `manager` | Creates a product (RBAC) |
| `DELETE` | `/products/{product_id}` | `admin` | Deletes a product (RBAC) |
| `GET` | `/orders/{order_id}` | Owner or `admin` | Object-level authorization (`403` for other users, `404` if missing) |

## Testing with `curl`

### 1. Authenticate and fetch your profile

```bash
TOKEN=$(curl -s -X POST http://127.0.0.1:8090/auth/login \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=admin@example.com&password=password123" \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])")

curl -s http://127.0.0.1:8090/users/me \
  -H "Authorization: Bearer $TOKEN"
```

### 2. Test RBAC and object-level authorization

```bash
# Grab tokens for each seeded role
ADMIN=$(curl -s -X POST http://127.0.0.1:8090/auth/login \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=admin@example.com&password=password123" \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])")

MANAGER=$(curl -s -X POST http://127.0.0.1:8090/auth/login \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=manager@example.com&password=password123" \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])")

USER=$(curl -s -X POST http://127.0.0.1:8090/auth/login \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=user@example.com&password=password123" \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])")

# create_product (admin, manager -> 200; user -> 403)
curl -i -X POST http://127.0.0.1:8090/products -H "Authorization: Bearer $MANAGER"
curl -i -X POST http://127.0.0.1:8090/products -H "Authorization: Bearer $USER"

# delete_product (admin -> 200; manager, user -> 403)
curl -i -X DELETE http://127.0.0.1:8090/products/1 -H "Authorization: Bearer $ADMIN"
curl -i -X DELETE http://127.0.0.1:8090/products/1 -H "Authorization: Bearer $MANAGER"

# get_order (owner or admin -> 200; other user -> 403; missing -> 404)
curl -i http://127.0.0.1:8090/orders/3 -H "Authorization: Bearer $USER"
curl -i http://127.0.0.1:8090/orders/1 -H "Authorization: Bearer $USER"
curl -i http://127.0.0.1:8090/orders/3 -H "Authorization: Bearer $ADMIN"
curl -i http://127.0.0.1:8090/orders/99 -H "Authorization: Bearer $ADMIN"
```

## Notes for Production

- Require `JWT_SECRET_KEY` (e.g., `os.environ["JWT_SECRET_KEY"]`) with no random fallback so misconfigured deployments fail fast.
- Never commit secrets to version control.
- Replace `FAKE_USERS_DB` and `FAKE_ORDERS_DB` with real database queries based on `models.sql`.
