from pwdlib import PasswordHash

password_hash = PasswordHash.recommended()

def hash_password(password: str) -> str:
    return password_hash.hash(password)

def verify_password(
    plain_password: str,
    hashed_password: str
) -> bool:
    return password_hash.verify(
        plain_password, 
        hashed_password
    )

def main():
    password = "[PASSWORD]"
    hashed_password = hash_password(password)
    print(f"Hashed password: {hashed_password}")
    print(f"Password verified: {verify_password(password, hashed_password)}")

if __name__ == "__main__":
    main()