"""Excel / CSV contact import: column detection, validation, de-duplication."""
import csv
import json
import re
from pathlib import Path

import pandas as pd
from email_validator import EmailNotValidError, validate_email

ALLOWED_EXTENSIONS = {".csv", ".txt", ".xlsx", ".xlsm"}

_SIMPLE_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

HEADER_HINTS = {
    "email": ["email", "e-mail", "email address", "e-mail address", "mail", "email id",
              "emailid", "email_address", "work email", "business email", "contact email"],
    "name": ["name", "full name", "fullname", "full_name", "contact name", "contact", "customer name"],
    "first_name": ["first name", "firstname", "first_name", "first", "given name", "fname"],
    "last_name": ["last name", "lastname", "last_name", "last", "surname", "family name", "lname"],
    "company": ["company", "company name", "organization", "organisation", "business",
                "business name", "account", "firm", "employer"],
}


def normalize_email(value):
    """Return the normalised address, or None if it is not a valid e-mail."""
    if value is None:
        return None
    candidate = str(value).strip().strip("<>").strip().strip(";,").strip()
    if candidate.lower().startswith("mailto:"):
        candidate = candidate[7:]
    if not candidate or not _SIMPLE_EMAIL.match(candidate) or len(candidate) > 254:
        return None
    try:
        info = validate_email(candidate, check_deliverability=False)
    except EmailNotValidError:
        return None
    return info.normalized.lower()


def _clean(value):
    if value is None:
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    text = str(value).strip()
    return "" if text.lower() in ("nan", "none", "null") else text


def _sniff_delimiter(path, encoding):
    """Detect , ; tab or | (Excel in many locales saves CSV with ';')."""
    with open(path, "r", encoding=encoding, errors="strict", newline="") as fh:
        sample = fh.read(64 * 1024)
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        first = sample.splitlines()[0] if sample else ""
        counts = {d: first.count(d) for d in (",", ";", "\t", "|")}
        best = max(counts, key=counts.get)
        return best if counts[best] else ","


def read_table(path):
    """Read a CSV or Excel file into a DataFrame of strings."""
    ext = Path(path).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError("Unsupported file type. Upload .xlsx, .xlsm or .csv")

    def _read(header):
        if ext in (".xlsx", ".xlsm"):
            return pd.read_excel(path, dtype=str, header=header, engine="openpyxl")
        last_error = None
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                return pd.read_csv(path, dtype=str, header=header, sep=_sniff_delimiter(path, enc),
                                   engine="python", encoding=enc, skip_blank_lines=True)
            except UnicodeDecodeError as exc:
                last_error = exc
            except pd.errors.EmptyDataError:
                return pd.DataFrame()
        raise ValueError(f"Could not read the CSV file: {last_error}")

    try:
        df = _read(0)
    except ValueError:
        raise
    except Exception as exc:  # corrupt files, wrong format ...
        raise ValueError(f"Could not read the file: {exc}")

    # A file without a header row: the first e-mail ended up as a column name.
    if len(df.columns) and any(normalize_email(c) for c in df.columns):
        df = _read(None)
        df.columns = [f"Column {i + 1}" for i in range(len(df.columns))]

    df.columns = [str(c).strip() or f"Column {i + 1}" for i, c in enumerate(df.columns)]
    # De-duplicate repeated header names
    seen = {}
    cols = []
    for c in df.columns:
        if c in seen:
            seen[c] += 1
            cols.append(f"{c} ({seen[c]})")
        else:
            seen[c] = 0
            cols.append(c)
    df.columns = cols
    df = df.dropna(how="all")
    return df


def detect_columns(df):
    """Guess which columns hold e-mail, name, first/last name and company."""
    mapping = {k: None for k in HEADER_HINTS}
    lowered = {c: re.sub(r"\s+", " ", c.lower().replace("_", " ")).strip() for c in df.columns}

    for field, hints in HEADER_HINTS.items():
        for col, low in lowered.items():
            if low in hints and col not in mapping.values():
                mapping[field] = col
                break

    if mapping["email"] is None:
        for col, low in lowered.items():
            if ("email" in low or "e-mail" in low) and col not in mapping.values():
                mapping["email"] = col
                break

    # Content-based fallback: the column with the most valid addresses.
    if mapping["email"] is None and len(df):
        sample = df.head(200)
        best, best_ratio = None, 0.0
        for col in df.columns:
            values = [v for v in sample[col].tolist() if _clean(v)]
            if not values:
                continue
            ratio = sum(1 for v in values if normalize_email(v)) / len(values)
            if ratio > best_ratio:
                best, best_ratio = col, ratio
        if best is not None and best_ratio >= 0.3:
            mapping["email"] = best
    return mapping


def preview(df, rows=8):
    head = df.head(rows).fillna("")
    return {
        "columns": list(df.columns),
        "rows": [[_clean(v) for v in r] for r in head.values.tolist()],
        "total_rows": int(len(df)),
        "mapping": detect_columns(df),
    }


def _snake(key):
    key = re.sub(r"[^0-9a-zA-Z]+", "_", str(key).strip().lower()).strip("_")
    return key or "field"


def import_contacts(db, df, mapping, group_id=None, source=None, update_existing=False):
    """Insert valid, de-duplicated contacts. Returns a summary dict."""
    email_col = mapping.get("email")
    if not email_col or email_col not in df.columns:
        raise ValueError("Select the column that contains the e-mail addresses.")

    mapped_cols = {c for c in mapping.values() if c}
    extra_cols = [c for c in df.columns if c not in mapped_cols]

    summary = {"total_rows": int(len(df)), "valid": 0, "invalid": 0, "duplicates_in_file": 0,
               "already_existing": 0, "updated": 0, "imported": 0, "added_to_group": 0,
               "invalid_samples": []}

    records, seen = [], set()
    for row_no, row in enumerate(df.to_dict(orient="records"), start=2):
        raw_email = _clean(row.get(email_col))
        email = normalize_email(raw_email)
        if not email:
            summary["invalid"] += 1
            if len(summary["invalid_samples"]) < 15:
                summary["invalid_samples"].append({"row": row_no, "value": raw_email or "(empty)"})
            continue
        if email in seen:
            summary["duplicates_in_file"] += 1
            continue
        seen.add(email)

        def field(key, limit):
            col = mapping.get(key)
            return _clean(row.get(col))[:limit] if col else ""

        first, last = field("first_name", 120), field("last_name", 120)
        name = field("name", 255) or " ".join(p for p in (first, last) if p)
        custom = {_snake(c): _clean(row.get(c)) for c in extra_cols if _clean(row.get(c))}
        records.append({
            "email": email, "name": name or None, "first_name": first or None,
            "last_name": last or None, "company": field("company", 255) or None,
            "custom_fields": json.dumps(custom, ensure_ascii=False) if custom else None,
        })
    summary["valid"] = len(records)

    chunk = 500
    for i in range(0, len(records), chunk):
        part = records[i:i + chunk]
        emails = [r["email"] for r in part]
        placeholders = ",".join(["%s"] * len(emails))
        existing = {r["email"] for r in db.query(
            f"SELECT email FROM contacts WHERE email IN ({placeholders})", emails)}
        new_rows = [r for r in part if r["email"] not in existing]
        summary["already_existing"] += len(part) - len(new_rows)

        if new_rows:
            res = db.executemany(
                "INSERT IGNORE INTO contacts (email, name, first_name, last_name, company, custom_fields, source) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [(r["email"], r["name"], r["first_name"], r["last_name"], r["company"],
                  r["custom_fields"], (source or "import")[:255]) for r in new_rows])
            summary["imported"] += max(res.rowcount, 0)

        if update_existing and existing:
            for r in part:
                if r["email"] in existing:
                    res = db.execute(
                        "UPDATE contacts SET name=COALESCE(%s,name), first_name=COALESCE(%s,first_name), "
                        "last_name=COALESCE(%s,last_name), company=COALESCE(%s,company), "
                        "custom_fields=COALESCE(%s,custom_fields) WHERE email=%s",
                        (r["name"], r["first_name"], r["last_name"], r["company"],
                         r["custom_fields"], r["email"]))
                    summary["updated"] += 1 if res.rowcount else 0

        if group_id:
            res = db.execute(
                f"INSERT IGNORE INTO contact_group_members (group_id, contact_id) "
                f"SELECT %s, id FROM contacts WHERE email IN ({placeholders})",
                [group_id] + emails)
            summary["added_to_group"] += max(res.rowcount, 0)
    return summary
