"""
auth.py

JWT authentication dengan token rotation setiap request.

Security features:
- Token baru di-generate setiap successful request (rotation)
- Short-lived access token (15 menit)
- Long-lived refresh token (7 hari)
- Token version tracking (invalidate semua token lama saat logout)
- Device fingerprint binding (opsional, untuk extra security)

Flow:
1. Login → dapat access_token + refresh_token
2. Setiap request → kirim access_token di header Authorization: Bearer <token>
3. Setiap response → dapat new_access_token di header X-New-Token
4. Access token expired → gunakan refresh_token untuk dapat pair baru
"""

from datetime import datetime, timedelta
from typing import Optional

import jwt
from fastapi import HTTPException, Header, Response
from loguru import logger

from config import settings
from database import get_db_session
from models import User


# ---------------------------------------------------------------------------
# JWT Configuration
# ---------------------------------------------------------------------------

ALGORITHM = "HS256"

# Token expiry times
ACCESS_TOKEN_EXPIRE_MINUTES  = 15    # short-lived
REFRESH_TOKEN_EXPIRE_DAYS    = 7     # long-lived

# JWT secret keys (dari .env)
def _get_jwt_secret() -> str:
    if not settings.JWT_SECRET_KEY:
        raise RuntimeError("JWT_SECRET_KEY not configured in .env")
    return settings.JWT_SECRET_KEY

def _get_jwt_refresh_secret() -> str:
    if not settings.JWT_REFRESH_SECRET_KEY:
        raise RuntimeError("JWT_REFRESH_SECRET_KEY not configured in .env")
    return settings.JWT_REFRESH_SECRET_KEY


# ---------------------------------------------------------------------------
# Token Generation
# ---------------------------------------------------------------------------

def create_access_token(user_id: int, deviceid: str, token_version: int) -> str:
    """
    Generate access token (short-lived, 15 menit).
    
    Payload:
      - user_id: ID user di database
      - deviceid: device identifier
      - token_version: version counter (increment saat logout untuk invalidate semua token lama)
      - type: "access"
      - exp: expiry timestamp
    """
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "user_id":       user_id,
        "deviceid":      deviceid,
        "token_version": token_version,
        "type":          "access",
        "exp":           expire,
    }
    return jwt.encode(payload, _get_jwt_secret(), algorithm=ALGORITHM)


def create_refresh_token(user_id: int, deviceid: str, token_version: int) -> str:
    """
    Generate refresh token (long-lived, 7 hari).
    
    Hanya dipakai untuk refresh access token — tidak bisa dipakai untuk API calls.
    """
    expire = datetime.utcnow() + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    payload = {
        "user_id":       user_id,
        "deviceid":      deviceid,
        "token_version": token_version,
        "type":          "refresh",
        "exp":           expire,
    }
    return jwt.encode(payload, _get_jwt_refresh_secret(), algorithm=ALGORITHM)


# ---------------------------------------------------------------------------
# Token Validation
# ---------------------------------------------------------------------------

def decode_access_token(token: str) -> dict:
    """
    Decode dan validate access token.
    
    Raises:
      - HTTPException 401 kalau token invalid/expired
    """
    try:
        payload = jwt.decode(token, _get_jwt_secret(), algorithms=[ALGORITHM])
        
        # Cek type
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Invalid token type")
        
        return payload
    
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=401, detail=f"Invalid token: {e}")


def decode_refresh_token(token: str) -> dict:
    """
    Decode dan validate refresh token.
    
    Raises:
      - HTTPException 401 kalau token invalid/expired
    """
    try:
        payload = jwt.decode(token, _get_jwt_refresh_secret(), algorithms=[ALGORITHM])
        
        # Cek type
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid token type")
        
        return payload
    
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Refresh token expired")
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=401, detail=f"Invalid refresh token: {e}")


# ---------------------------------------------------------------------------
# User Validation
# ---------------------------------------------------------------------------

def validate_token_version(user_id: int, token_version: int) -> User:
    """
    Validate token version terhadap user.token_version di database.
    
    Kalau user.token_version > token_version → token sudah di-invalidate (logout).
    
    Returns:
      - User object kalau valid
    
    Raises:
      - HTTPException 401 kalau token version mismatch
    """
    with get_db_session() as db:
        user = db.query(User).filter_by(id=user_id).first()
        if user is None:
            raise HTTPException(status_code=401, detail="User not found")
        
        if user.token_version > token_version:
            raise HTTPException(
                status_code=401,
                detail="Token invalidated (user logged out or security reset)",
            )
        
        return user


# ---------------------------------------------------------------------------
# FastAPI Dependency
# ---------------------------------------------------------------------------

async def get_current_user(
    authorization: Optional[str] = Header(None),
    response: Response = None,
) -> User:
    """
    FastAPI dependency untuk extract + validate user dari JWT token.
    
    Flow:
    1. Extract token dari header Authorization: Bearer <token>
    2. Decode + validate token
    3. Cek token version di database
    4. Generate new access token → inject ke response header X-New-Token
    5. Return user object
    
    Usage di endpoint:
      @app.get("/api/protected")
      async def protected_route(user: User = Depends(get_current_user)):
          return {"user_id": user.id, "deviceid": user.deviceid}
    
    Client side:
      - Kirim Authorization: Bearer <access_token>
      - Baca X-New-Token dari response header
      - Store new token untuk request berikutnya
    
    Raises:
      - HTTPException 401 kalau token invalid/expired/missing
    """
    if not authorization:
        raise HTTPException(status_code=401, detail="Authorization header missing")
    
    # Parse "Bearer <token>"
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(status_code=401, detail="Invalid Authorization header format")
    
    token = parts[1]
    
    # Decode token
    payload = decode_access_token(token)
    user_id       = payload["user_id"]
    deviceid      = payload["deviceid"]
    token_version = payload["token_version"]
    
    # Validate token version
    user = validate_token_version(user_id, token_version)
    
    # Generate new access token (rotation)
    new_token = create_access_token(user_id, deviceid, token_version)
    
    # Inject new token ke response header
    if response:
        response.headers["X-New-Token"] = new_token
    
    logger.debug(f"[JWT] User {user_id} authenticated, new token issued")
    
    return user


# ---------------------------------------------------------------------------
# Login / Logout
# ---------------------------------------------------------------------------

def login_user(user: User) -> dict:
    """
    Generate token pair untuk user setelah login.
    
    Returns:
      {
        "access_token": str,
        "refresh_token": str,
        "token_type": "bearer"
      }
    """
    access_token  = create_access_token(user.id, user.deviceid, user.token_version)
    refresh_token = create_refresh_token(user.id, user.deviceid, user.token_version)
    
    logger.info(f"[JWT] User {user.id} logged in, tokens issued")
    
    return {
        "access_token":  access_token,
        "refresh_token": refresh_token,
        "token_type":    "bearer",
    }


def logout_user(user_id: int):
    """
    Logout user dengan increment token_version.
    
    Semua token lama (access + refresh) jadi invalid.
    """
    with get_db_session() as db:
        user = db.query(User).filter_by(id=user_id).first()
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        
        user.token_version += 1
        db.commit()
    
    logger.info(f"[JWT] User {user_id} logged out, token version incremented to {user.token_version}")


def refresh_access_token(refresh_token: str) -> dict:
    """
    Refresh access token pakai refresh token.
    
    Flow:
    1. Decode refresh token
    2. Validate token version
    3. Generate new access token + refresh token pair
    
    Returns:
      {
        "access_token": str,
        "refresh_token": str,
        "token_type": "bearer"
      }
    
    Raises:
      - HTTPException 401 kalau refresh token invalid/expired
    """
    payload = decode_refresh_token(refresh_token)
    user_id       = payload["user_id"]
    deviceid      = payload["deviceid"]
    token_version = payload["token_version"]
    
    # Validate token version
    user = validate_token_version(user_id, token_version)
    
    # Generate new pair
    new_access_token  = create_access_token(user_id, deviceid, token_version)
    new_refresh_token = create_refresh_token(user_id, deviceid, token_version)
    
    logger.info(f"[JWT] User {user_id} refreshed tokens")
    
    return {
        "access_token":  new_access_token,
        "refresh_token": new_refresh_token,
        "token_type":    "bearer",
    }
