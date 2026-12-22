"""Synthetic files for the demo, each built to show one situation."""

import csv
import io

from app.synthetic import people, value

ENGLISH = [
    ("Member ID", "member_id"), ("First Name", "first_name"), ("Last Name", "last_name"),
    ("Date of Birth", "birth_mdy"), ("Gender", "sex_word"), ("Email Address", "email"),
    ("Phone Number", "phone"), ("Plan", "plan"), ("Effective Date", "start_mdy"),
    ("Termination Date", "end_mdy"),
]  # fmt: skip
CHANGED = [("Cell", kind) if header == "Phone Number" else (header, kind)
           for header, kind in ENGLISH] + [("Comments", "note")]  # fmt: skip
SPANISH = [
    ("Nro. Afiliado", "member_id"), ("Apellidos y Nombres", "full_name"),
    ("Fecha de Nacimiento", "birth_dmy"), ("Sexo", "sex_es"), ("Correo", "email"),
    ("Celular", "phone"), ("Plan", "plan"), ("Vigencia Desde", "start_dmy"),
    ("Vigencia Hasta", "end_dmy"), ("Observaciones", "note"),
]  # fmt: skip
LEGACY = [
    ("MBR_NO", "member_id"), ("SUBSC_FNM", "first_name"), ("SUBSC_LNM", "last_name"),
    ("BRTH_DT", "birth_ymd"), ("GNDR_CD", "sex_code"), ("PLN_CD", "plan"),
    ("EFF_DT", "start_ymd"), ("TRM_DT", "end_ymd"), ("REC_TYP", "constant"),
]  # fmt: skip


def _csv(columns, crowd, delimiter=",", edits=()) -> str:
    rows = [[value(kind, person) for _, kind in columns] for person in crowd]
    for row, column, text in edits:
        rows[row][column] = text
    out = io.StringIO()
    writer = csv.writer(out, delimiter=delimiter, lineterminator="\n")
    writer.writerow([header for header, _ in columns])
    writer.writerows(rows)
    return out.getvalue()


def _build() -> list[dict]:
    clinic_a = people(120, 1)
    early_days = [p for p in people(400, 4) if p["birth"].day <= 12 and p["start"].day <= 12]
    for person in early_days:
        person["end"] = None
    broken = [(7, 3, "02/31/1980"), (18, 0, ""), (33, 0, "M0110005"), (52, 9, "01/01/2020")]
    return [
        {
            "id": "a-january",
            "client": "Clinic A",
            "name": "clinic_a_january.csv",
            "shows": "First file from a client, with four bad rows",
            "content": _csv(ENGLISH, clinic_a[:100], edits=broken),
        },
        {
            "id": "a-february",
            "client": "Clinic A",
            "name": "clinic_a_february.csv",
            "shows": "Next month: one column renamed, one added",
            "content": _csv(CHANGED, clinic_a[:110]),
        },
        {
            "id": "a-march",
            "client": "Clinic A",
            "name": "clinic_a_march.csv",
            "shows": "Same layout as February, so nobody has to review it",
            "content": _csv(CHANGED, clinic_a),
        },
        {
            "id": "b",
            "client": "Clinic B",
            "name": "clinica_b_afiliados.csv",
            "shows": "Spanish headers, semicolons, day-first dates",
            "content": _csv(SPANISH, people(80, 2), delimiter=";"),
        },
        {
            "id": "c",
            "client": "Clinic C",
            "name": "CLINC_MBR_EXTRACT.csv",
            "shows": "Abbreviated headers from an old system",
            "content": _csv(LEGACY, people(90, 3)),
        },
        {
            "id": "d",
            "client": "Clinic D",
            "name": "clinic_d_roster.csv",
            "shows": "Dates that are valid both month-first and day-first",
            "content": _csv(ENGLISH[:4] + ENGLISH[7:9], early_days),
        },
    ]


SAMPLES = {sample["id"]: sample for sample in _build()}
