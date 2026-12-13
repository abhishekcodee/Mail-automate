"""Helpers shared by API blueprints."""
from flask import jsonify, request


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def payload():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def ok(**kwargs):
    return jsonify(ok=True, **kwargs)


def to_int(value, default=None, lo=None, hi=None):
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    if lo is not None and v < lo:
        v = lo
    if hi is not None and v > hi:
        v = hi
    return v


def pagination():
    page = to_int(request.args.get("page"), 1, lo=1)
    per_page = to_int(request.args.get("per_page"), 25, lo=5, hi=500)
    return page, per_page, (page - 1) * per_page


def id_list(values):
    out = []
    for v in values or []:
        i = to_int(v)
        if i and i > 0:
            out.append(i)
    return list(dict.fromkeys(out))


def placeholders(n):
    return ",".join(["%s"] * n)


def text(data, key, limit, required=False, label=None):
    value = data.get(key)
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise ApiError(f"{label or key.replace('_', ' ').capitalize()} is required.")
    if len(value) > limit:
        raise ApiError(f"{label or key} is too long (max {limit} characters).")
    return value
