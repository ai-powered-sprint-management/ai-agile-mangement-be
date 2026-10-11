from app.auth import create_access_token, decode_access_token, hash_password, verify_password


def test_password_hash_round_trip():
    stored = hash_password("secret")
    assert verify_password("secret", stored)
    assert not verify_password("wrong", stored)


def test_jwt_contains_identity_and_role():
    claims = decode_access_token(create_access_token("suraj", "Admin"))
    assert claims == {"username": "suraj", "role": "Admin"}