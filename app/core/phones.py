def phone_variants(phone: str | None) -> list[str]:
    """Equivalent spellings of one phone, including Egyptian mobile forms."""
    if not phone or not phone.strip():
        return []
    compact = "".join(character for character in phone.strip() if character.isdigit() or character == "+")
    digits = "".join(character for character in compact if character.isdigit())
    forms: list[str] = []

    def add(value: str) -> None:
        if value and value not in forms:
            forms.append(value)

    add(phone.strip())
    add(compact)
    add(digits)
    if len(digits) == 11 and digits.startswith("0"):
        add(f"+2{digits}")
        add(f"2{digits}")
    elif len(digits) == 12 and digits.startswith("20"):
        add(f"+{digits}")
        add(f"0{digits[2:]}")
    elif len(digits) == 14 and digits.startswith("0020"):
        local = f"0{digits[4:]}"
        add(local)
        add(f"+20{digits[4:]}")
    return forms


def canonical_phone(phone: str) -> str:
    for form in phone_variants(phone):
        if form.startswith("+"):
            return form
    stripped = phone.strip()
    return stripped or phone
