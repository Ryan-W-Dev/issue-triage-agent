import os
from dataclasses import dataclass

# USD per million tokens (input, output). Used only for the cost estimate in the run summary.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


@dataclass(frozen=True)
class Settings:
    model: str = "claude-opus-5-5"
    effort: str = "medium"
    max_steps: int = 12
    max_tokens: int = 16000
    max_labels: int = 4
    max_comment_chars: int = 1500

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            model=os.environ.get("TRIAGE_MODEL", cls.model),
            effort=os.environ.get("TRIAGE_EFFORT", cls.effort),
            max_steps=int(os.environ.get("TRIAGE_MAX_STEPS", cls.max_steps)),
        )


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float | None:
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000
