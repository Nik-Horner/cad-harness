"""Opt-in single-draw spend reservations; uncertainty never authorizes a retry."""
from decimal import Decimal
import json


def claim_draw(work, limit):
    """A guarded invocation cannot reset another draw's liability or logs."""
    for name in ("api.jsonl", "provider-requests.jsonl", "spend.jsonl", "output.step"):
        if (work / name).exists() or (work / name).is_symlink():
            raise ValueError("Guarded tests require a fresh run directory; preserve prior checkpoints and liabilities")
    try:
        with (work / "guarded-draw.json").open("x", encoding="utf-8") as fh:
            json.dump({"max_cost_usd": limit, "draws": 1, "reuse_allowed": False}, fh)
    except FileExistsError as exc:
        raise ValueError("This guarded draw was already claimed; no restart or budget reset") from exc


class SpendLimitReached(RuntimeError):
    pass


def usage_cost(usage):
    iterations = usage.get("iterations")
    rows = iterations if isinstance(iterations, list) and iterations else [usage]
    total = Decimal(0)
    for row in rows:
        if not isinstance(row, dict) or not {"input_tokens", "output_tokens"} <= row.keys():
            raise ValueError("Missing provider input/output accounting")
        def tokens(key, source=row):
            value = source.get(key, 0)
            if type(value) is not int or value < 0:
                raise ValueError("Invalid provider token accounting")
            return Decimal(value)
        creation = tokens("cache_creation_input_tokens")
        detail = row.get("cache_creation")
        if detail is not None:
            if not isinstance(detail, dict):
                raise ValueError("Invalid cache accounting")
            five, hour = tokens("ephemeral_5m_input_tokens", detail), tokens("ephemeral_1h_input_tokens", detail)
            if five + hour != creation:
                raise ValueError("Cache TTL counts differ from cache creation total")
        else:
            five, hour = Decimal(0), creation
        total += (tokens("input_tokens") * 4 + tokens("output_tokens") * 20
                  + tokens("cache_read_input_tokens") * Decimal(".2") + five * 5 + hour * 8) / 1_000_000
    return total


class SpendGuard:
    """Count free, reserve conservatively before dispatch, reconcile actual usage.

    Token counts are provider estimates. Reservation assumes every input token
    is a new one-hour cache write, adds 10% plus 4096 tokens of headroom, and
    reserves the full unchanged output allowance. Unknown calls stay reserved.
    This is a local estimate guard, not a provider invoice or account limit.
    """
    def __init__(self, limit, model, record):
        self.limit = Decimal(str(limit))
        if not self.limit.is_finite() or self.limit <= 0:
            raise ValueError("Spend limit must be finite and positive")
        if model != "claude-opus-5-5":
            raise ValueError("Spend guard requires the audited Opus 5.5 standard pricing")
        self.spent = Decimal(0)
        self.reserved = Decimal(0)
        self.record = record

    def authorize(self, client, kwargs, kind):
        if self.reserved:
            raise SpendLimitReached("Previous provider liability unresolved; no new paid request")
        payload = {key: kwargs[key] for key in ("model", "system", "messages", "tools")}
        if "extra_headers" in kwargs:
            payload["extra_headers"] = kwargs["extra_headers"]
        count = client.beta.messages.count_tokens(**payload).input_tokens
        if type(count) is not int or count < 0:
            raise ValueError("Invalid provider token estimate; no paid request")
        instructions = kwargs.get("extra_body", {}).get("compaction", {}).get("instructions")
        if instructions:
            extra = client.messages.count_tokens(model=kwargs["model"], messages=[{
                "role": "user", "content": instructions}]).input_tokens
            if type(extra) is not int or extra < 0:
                raise ValueError("Invalid summary token estimate; no paid request")
            count += extra
        reservation = (Decimal((count * 11 + 9) // 10 + 4096) * 8
                       + Decimal(kwargs["max_tokens"]) * 20) / 1_000_000
        event = {"kind": kind, "limit_usd": float(self.limit), "logged_usd": float(self.spent),
                 "input_token_estimate": count, "reservation_usd": float(reservation)}
        if self.spent + reservation > self.limit:
            self.record(dict(event, status="blocked_before_dispatch"))
            raise SpendLimitReached(f"Next {kind} reservation would exceed ${self.limit}; "
                                    f"logged ${self.spent}. Checkpoint preserved; incomplete is not verified")
        self.record(dict(event, status="reserved"))
        self.reserved = reservation

    def rejected(self, status_code):
        if status_code not in (400, 401, 403, 404, 422, 429):
            raise ValueError("Unknown provider outcome must remain reserved")
        self.record({"status": "provider_rejected", "status_code": status_code,
                     "reservation_usd": float(self.reserved), "logged_usd": float(self.spent),
                     "limit_usd": float(self.limit)})
        self.reserved = Decimal(0)

    def settle(self, raw):
        usage = raw.get("usage")
        if not isinstance(usage, dict) or not any(key in usage for key in ("input_tokens", "iterations")):
            raise ValueError("Missing provider usage; paid liability remains reserved")
        actual = usage_cost(usage)
        self.record({"status": "settled", "id": raw.get("id"), "usage": usage,
                     "actual_usd": float(actual), "logged_usd": float(self.spent + actual),
                     "reservation_usd": float(self.reserved), "limit_usd": float(self.limit)})
        self.spent += actual
        self.reserved = Decimal(0)
        if self.spent > self.limit:
            raise SpendLimitReached("Actual provider usage exceeded the local estimate ceiling; no further dispatch")
