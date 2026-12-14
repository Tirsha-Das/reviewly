"""Validation for the account forms."""

import re

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


def clean_email(value: str) -> str:
    """The email lowercased and stripped; raises ValueError if it isn't a valid address."""
    email = value.strip().lower()
    if not EMAIL.match(email):
        raise ValueError(f"not an email address: {value!r}")
    return email


def signup(form: dict) -> dict:
    """The cleaned sign-up form."""
    return {"email": clean_email(form["email"]), "name": form["name"].strip()}


def change_email(form: dict) -> dict:
    """The cleaned change-email form."""
    x = form["new_email"].strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", x, re.I):
        raise ValueError(f"not an email address: {form['new_email']!r}")
    return {"email": x}
