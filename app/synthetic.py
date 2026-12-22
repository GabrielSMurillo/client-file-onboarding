"""Seeded synthetic values. No value here describes a real person."""

import random
from datetime import date, timedelta

FIRST = "Ana Luis Marta Carlos Elena Diego Sofia Pablo Julia Mateo Irene Tomas Clara Hugo".split()
LAST = "Rojas Vega Mora Silva Castro Pardo Leon Rios Nieto Duarte Campos Soto Prieto Luna".split()
PLANS = ["HMO-100", "HMO-200", "PPO-300", "PPO-500", "EPO-150"]
FORMATS = {"iso": "%Y-%m-%d", "mdy": "%m/%d/%Y", "dmy": "%d/%m/%Y", "ymd": "%Y%m%d"}


def value(kind: str, person: dict) -> str:
    """Render one attribute of a person in the style a client would use."""
    head, _, tail = kind.partition("_")
    if head in ("birth", "start", "end", "recent"):
        day = person[head]
        return day.strftime(FORMATS[tail]) if day else ""
    return {
        "member_id": person["member_id"],
        "other_id": person["other_id"],
        "first_name": person["first"],
        "last_name": person["last"],
        "full_name": f"{person['last']}, {person['first']}",
        "sex_word": {"F": "Female", "M": "Male"}[person["sex"]],
        "sex_es": {"F": "Femenino", "M": "Masculino"}[person["sex"]],
        "sex_code": person["sex"],
        "email": f"{person['first']}.{person['last']}{person['n']}@example.com".lower().replace(
            " ", ""
        ),
        "phone": f"(555) 01{person['n'] % 10}-{1000 + person['n']}",
        "plan": person["plan"],
        "note": "renewal" if person["n"] % 7 == 0 else "",
        "constant": "D",
    }[kind]


def people(count: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    result = []
    for n in range(count):
        start = date(2026, 1, 1) + timedelta(days=rng.randrange(330))
        result.append(
            {
                "n": n,
                "member_id": f"M{seed:02d}{10000 + n}",
                "other_id": f"{700000 + rng.randrange(90000)}",
                "first": rng.choice(FIRST),
                "last": f"{rng.choice(LAST)} {rng.choice(LAST)}",
                "sex": rng.choice("FM"),
                "birth": date(1950, 1, 1) + timedelta(days=rng.randrange(20000)),
                "start": start,
                "end": start + timedelta(days=365) if rng.random() < 0.3 else None,
                "recent": date(2026, 6, 1) + timedelta(days=rng.randrange(150)),
                "plan": rng.choice(PLANS),
            }
        )
    return result


def table(columns: list[tuple[str, str]], count: int, seed: int) -> tuple[list[str], list[list]]:
    """Return (headers, rows) for (header, value kind) pairs."""
    rows = [[value(kind, person) for _, kind in columns] for person in people(count, seed)]
    return [header for header, _ in columns], rows
