import jwt
from datetime import datetime, timedelta, timezone
import secrets
import os

# SECRET_KEY = "5a120f091608ed44e7868d7c0d590ca28fd2fa630c6939e9500f0c98d835acfb"
SECRET_KEY = os.environ.get("JWT_SECRET_KEY") or secrets.token_hex(32)
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 15

def create_access_token(user_id: int, role: str):
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": now + timedelta(
            minutes=ACCESS_TOKEN_EXPIRE_MINUTES
        )
    }

    return jwt.encode(
        payload, 
        SECRET_KEY, 
        algorithm=ALGORITHM
    )

def decode_access_token(token: str):
    try:
        return jwt.decode(
            token,
            SECRET_KEY,
            algorithms=[ALGORITHM]
        )
    except jwt.ExpiredSignatureError:
        return {"error": "Token expired"}
    except jwt.InvalidTokenError:
        return {"error": "Invalid token"}

def main():
    token = create_access_token(1, "admin")
    print(f"Access token: {token}")
    decoded_token = decode_access_token(token)
    print(f"Decoded token: {decoded_token}")

if __name__ == "__main__":
    main()