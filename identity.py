"""Ephemeral lab identities. Never put authorization scopes in the token."""
import hashlib
import hmac
import secrets

import jwt

USERS = ("alex", "jo", "pat", "robin", "lee")
ISSUER, AUDIENCE = "secured-retrieval-lab", "lab-console"


def credentials():
    return {user: secrets.token_urlsafe(12) for user in USERS}


def derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


class Identity:
    def __init__(self, passwords):
        self.key = secrets.token_bytes(32)
        self.revoked = {}
        self.accounts = {}
        for user in USERS:
            salt = secrets.token_bytes(16)
            self.accounts[user] = (salt, derive(passwords[user], salt))

    def matches(self, user, password):
        salt, target = self.accounts.get(user, self.accounts["lee"])
        return hmac.compare_digest(derive(password, salt), target) and user in USERS

    def issue(self, user, now):
        payload = {"sub": user, "jti": secrets.token_urlsafe(18), "iss": ISSUER,
                   "aud": AUDIENCE, "iat": now, "exp": now + 1800}
        return jwt.encode(payload, self.key, algorithm="HS256"), payload["exp"]

    def verify(self, header, now):
        if not header.startswith("Bearer ") or len(header) > 2048:
            return None
        try:
            # The same injectable UTC clock drives JWT and grant boundaries.
            claims = jwt.decode(
                header[7:], self.key, algorithms=["HS256"], issuer=ISSUER, audience=AUDIENCE,
                options={"verify_exp": False, "verify_iat": False,
                         "require": ["exp", "iat", "sub", "jti", "iss", "aud"]},
            )
            if (type(claims["iat"]) is int and type(claims["exp"]) is int
                    and claims["iat"] <= now < claims["exp"] and claims["jti"] not in self.revoked):
                return claims
        except jwt.InvalidTokenError:
            pass
        return None

    def revoke(self, claims, now):
        self.revoked = {key: exp for key, exp in self.revoked.items() if exp > now}
        self.revoked[claims["jti"]] = claims["exp"]
