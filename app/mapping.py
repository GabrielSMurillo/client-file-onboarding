"""Propose how the columns of a client file map to the member schema.

A column is accepted without a person only when its header is a known name, its values fit,
and no other column claims the same target. Everything else goes to review.
"""

import re
import unicodedata
from datetime import date, datetime

DATE_FORMATS = {
    "YYYY-MM-DD": "%Y-%m-%d",
    "YYYYMMDD": "%Y%m%d",
    "MM/DD/YYYY": "%m/%d/%Y",
    "DD/MM/YYYY": "%d/%m/%Y",
}
DATE_TARGETS = {"birth_date", "effective_date", "termination_date"}
SEX = {
    "f": "F", "female": "F", "femenino": "F", "feminino": "F", "mujer": "F",
    "m": "M", "male": "M", "masculino": "M", "hombre": "M",
}  # fmt: skip

SYNONYMS = {
    "member_id": "member id|member number|subscriber id|affiliate number|numero afiliado|matricula",
    "full_name": "name|full name|member name|apellidos y nombres|nombre completo|nome completo",
    "first_name": "first name|given name|nombre|nombres",
    "last_name": "last name|surname|family name|apellido|apellidos",
    "birth_date": "date of birth|birth date|birthdate|dob|birth|fecha de nacimiento"
    "|data de nascimento",
    "sex": "sex|gender|gender code|sex code|sexo|genero",
    "email": "email|e mail|email address|correo|correo electronico",
    "phone": "phone|phone number|mobile|home phone|celular|telefono|telefone",
    "plan_code": "plan|plan code|benefit plan|product|plano",
    "effective_date": "effective date|start date|start|coverage start|coverage effective date"
    "|enrollment date|vigencia desde|inicio da vigencia",
    "termination_date": "termination date|end date|end|coverage end|coverage termination date"
    "|vigencia hasta|fim da vigencia",
}
TARGETS = list(SYNONYMS)
KNOWN = {name: target for target, names in SYNONYMS.items() for name in names.split("|")}

ABBREVIATIONS = {
    "mbr": "member", "subsc": "subscriber", "no": "number", "nro": "numero", "num": "number",
    "#": "number", "fnm": "first name", "fname": "first name", "lnm": "last name",
    "lname": "last name", "brth": "birth", "dt": "date", "gndr": "gender", "cd": "code",
    "pln": "plan", "eff": "effective", "trm": "termination", "term": "termination",
    "cov": "coverage",
}  # fmt: skip


def normalize(header: str) -> str:
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", header)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(ABBREVIATIONS.get(t, t) for t in re.findall(r"[a-z0-9]+|#", text))


def parse_date(text: str, fmt: str) -> date | None:
    # strptime accepts unpadded parts, so "2026111" would pass as YYYYMMDD without this check.
    if fmt == "YYYYMMDD" and not re.fullmatch(r"\d{8}", text):
        return None
    try:
        return datetime.strptime(text, DATE_FORMATS[fmt]).date()
    except ValueError:
        return None


def profile(values: list[str]) -> dict:
    """Describe a column by its shape. The result holds no cell values."""
    filled = [v.strip() for v in values if v.strip()]

    def share(test) -> float:
        return round(sum(bool(test(v)) for v in filled) / len(filled), 3) if filled else 0.0

    return {
        "filled": round(len(filled) / len(values), 3) if values else 0.0,
        "distinct": round(len(set(filled)) / len(filled), 3) if filled else 0.0,
        "date_formats": [f for f in DATE_FORMATS if share(lambda v, f=f: parse_date(v, f)) >= 0.9],
        "email": share(lambda v: re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v)),
        "phone": share(lambda v: re.fullmatch(r"[+\d][\d\s().-]{6,}|\(\d+\)[\d\s.-]+", v)),
        "sex": share(lambda v: v.lower() in SEX),
        "has_digit": share(lambda v: re.search(r"\d", v)),
        "comma_name": share(lambda v: re.fullmatch(r"[^\W\d_][^\d,]*,[^\d,]+", v)),
    }


def fits(target: str, shape: dict) -> bool:
    """Could these values belong to this target?"""
    if shape["filled"] == 0:
        return False
    if target in DATE_TARGETS:
        return bool(shape["date_formats"])
    if target in ("email", "phone", "sex"):
        return shape[target] >= 0.9 and not shape["date_formats"]
    if target == "member_id":
        return shape["has_digit"] >= 0.9 and shape["distinct"] >= 0.9
    if target == "full_name":
        return shape["comma_name"] >= 0.9
    if target in ("first_name", "last_name"):
        return shape["has_digit"] == 0 and shape["comma_name"] == 0 and shape["email"] == 0
    return not shape["date_formats"]


def guess(name: str, shape: dict) -> str | None:
    """Suggest a target for a header that is not a known name. Always reviewed."""
    inside = [
        (len(known), target)
        for known, target in KNOWN.items()
        if f" {known} " in f" {name} " and fits(target, shape)
    ]
    if inside:
        return max(inside)[1]
    return next((t for t in ("email", "sex", "full_name", "phone") if fits(t, shape)), None)


def propose(headers: list[str], rows: list[list[str]], memory: dict | None = None) -> list[dict]:
    """Return one proposal per column.

    memory maps a header to the {"target", "date_format"} a person approved earlier.
    """
    memory = memory or {}
    columns = []
    for index, header in enumerate(headers):
        shape = profile([row[index] for row in rows])
        name = normalize(header)
        known = KNOWN.get(name)
        column = {
            "header": header,
            "target": None,
            "date_format": None,
            "origin": "rules",
            "review": True,
            "reason": "This header is not a known name.",
            "profile": shape,
        }
        columns.append(column)
        past = memory.get(header)
        if past and _still_valid(past, shape):
            column |= past | {"origin": "memory", "review": False}
            column["reason"] = "Approved in an earlier file from this client."
            continue
        if past:
            column |= {"target": past["target"]}
            column["reason"] = "The values no longer look like the ones approved earlier."
        elif known and fits(known, shape):
            column |= {"target": known, "review": False}
            column["reason"] = "Known header, and the values fit."
        elif known:
            column["reason"] = f"The header says {known}, but the values do not fit."
        else:
            column["target"] = guess(name, shape)
        if column["target"] in DATE_TARGETS:
            formats = shape["date_formats"]
            if len(formats) == 1:
                column["date_format"] = formats[0]
            elif formats:
                column["review"] = True
                column["reason"] = f"Every date is valid as {' and as '.join(formats)}."

    for target in TARGETS:
        rivals = [c for c in columns if c["target"] == target]
        if len(rivals) > 1:
            for column in rivals:
                if column["origin"] != "memory":
                    column["review"] = True
                    column["reason"] = f"{len(rivals)} columns could be {target}."
    return columns


def _still_valid(past: dict, shape: dict) -> bool:
    if past["target"] is None or shape["filled"] == 0:
        return True
    if past["target"] in DATE_TARGETS:
        return past["date_format"] in shape["date_formats"]
    return fits(past["target"], shape)


def problems(columns: list[dict]) -> list[str]:
    """Explain why a mapping cannot be loaded. An empty list means it can."""
    chosen = [c["target"] for c in columns if c["target"]]
    found = [f"{t} is mapped more than once" for t in TARGETS if chosen.count(t) > 1]
    found += [f"unknown target {t}" for t in sorted(set(chosen) - set(TARGETS))]
    needed = ["member_id", "birth_date", "effective_date"]
    if "full_name" not in chosen:
        needed += ["first_name", "last_name"]
    elif {"first_name", "last_name"} & set(chosen):
        found.append("use full_name or first_name and last_name, not both")
    found += [f"{t} is required" for t in needed if t not in chosen]
    found += [
        f"{c['header']} needs a date format"
        for c in columns
        if c["target"] in DATE_TARGETS and c["date_format"] not in DATE_FORMATS
    ]
    return found


def convert(columns: list[dict], row: list[str]) -> tuple[dict, list[str]]:
    """Turn one source row into a member. Any error means the row is quarantined."""
    member = dict.fromkeys(TARGETS)
    errors = []
    for column, text in zip(columns, row, strict=True):
        target, text = column["target"], text.strip()
        if not target or not text:
            continue
        if target in DATE_TARGETS:
            member[target] = parse_date(text, column["date_format"])
            if member[target] is None:
                errors.append(f"{target} is not a valid {column['date_format']} date")
        elif target == "sex":
            member[target] = SEX.get(text.lower())
            if member[target] is None:
                errors.append("sex has an unknown code")
        elif target == "email" and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", text):
            errors.append("email is not valid")
        else:
            member[target] = text
    if full := member.pop("full_name"):
        last, comma, first = (part.strip() for part in full.partition(","))
        if comma and first and last:
            member |= {"first_name": first, "last_name": last}
        else:
            errors.append("full name is not in 'Last, First' form")
    for target in ("member_id", "first_name", "last_name", "birth_date", "effective_date"):
        if member[target] is None and not any(e.startswith((target, "full name")) for e in errors):
            errors.append(f"{target} is missing")
    start, end = member["effective_date"], member["termination_date"]
    if start and end and end < start:
        errors.append("coverage ends before it starts")
    return member, errors
