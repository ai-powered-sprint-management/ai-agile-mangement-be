from getpass import getpass

from sqlalchemy import select

from app.auth import hash_password
from app.config import get_settings
from app.db import SessionLocal
from app.models import Project, User
from app.seed import _create_initial_project


def main() -> None:
    settings = get_settings()
    if settings.app_env.lower() != "production":
        raise RuntimeError("Create production administrators only with APP_ENV=production.")

    username = input("Admin username: ").strip()
    display_name = input("Admin display name: ").strip()
    password = getpass("Admin password (12+ characters): ")
    confirmation = getpass("Confirm password: ")
    if not username or not display_name:
        raise ValueError("Username and display name are required.")
    if len(password) < 12:
        raise ValueError("Production administrator passwords must be at least 12 characters.")
    if password != confirmation:
        raise ValueError("Passwords do not match.")

    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.username == username)):
            raise ValueError(f"User {username!r} already exists.")
        if not db.scalar(select(Project.id).where(Project.code == "NSP")):
            _create_initial_project(db)
        db.add(
            User(
                username=username,
                password_hash=hash_password(password),
                display_name=display_name,
                role="Admin",
            )
        )
        db.commit()
    print(f"Created administrator {username!r}.")


if __name__ == "__main__":
    main()
