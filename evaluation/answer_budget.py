"""Conservative, per-run limits for the approved text-only answer evaluation."""

from dataclasses import dataclass, field
from decimal import Decimal

import httpx

MODEL = "gpt-6-luna"
ENDPOINT = "https://api.openai.com/v1/chat/completions"
MAX_INPUT_TOKENS = 1_050_000
MAX_COMPLETION_TOKENS = 1024
MAX_MESSAGE_BYTES = 80_000
# Reserve long-context rates, including the higher cache-write rate, on every call.
INPUT_USD_PER_MILLION = Decimal("0.25")
OUTPUT_USD_PER_MILLION = Decimal("0.75")
ONE_MILLION = Decimal(1_000_000)
REQUEST_COST = (MAX_INPUT_TOKENS * INPUT_USD_PER_MILLION
                + MAX_COMPLETION_TOKENS * OUTPUT_USD_PER_MILLION) / ONE_MILLION


def budget_proposal(question_count):
    if type(question_count) is not int or question_count < 1:
        raise ValueError("Answer evaluation requires a positive question count")
    per_role = question_count * 2  # Answer and judge each permit one rubric retry.
    return {
        "model": MODEL,
        "endpoint": ENDPOINT,
        "service_tier": "default",
        "reasoning_effort": "none",
        "max_answer_requests": per_role,
        "max_judge_requests": per_role,
        "max_requests": 2 * per_role,
        "max_input_tokens": 2 * per_role * MAX_INPUT_TOKENS,
        "max_output_tokens": 2 * per_role * MAX_COMPLETION_TOKENS,
        "max_completion_tokens_per_request": MAX_COMPLETION_TOKENS,
        "input_usd_per_million_upper_rate": str(INPUT_USD_PER_MILLION),
        "output_usd_per_million_upper_rate": str(OUTPUT_USD_PER_MILLION),
        "max_provider_usage_usd": str(2 * per_role * REQUEST_COST),
    }


@dataclass
class AnswerBudget:
    limits: dict
    attempts: dict = field(default_factory=lambda: {"answer": 0, "judge": 0})
    verified_usage: dict = field(default_factory=lambda: {"answer": [0, 0], "judge": [0, 0]})

    def reserve(self, role):
        count = sum(self.attempts.values()) + 1
        if (role not in self.attempts or self.attempts[role] >= self.limits[f"max_{role}_requests"]
                or count > self.limits["max_requests"]
                or count * MAX_INPUT_TOKENS > self.limits["max_input_tokens"]
                or count * MAX_COMPLETION_TOKENS > self.limits["max_output_tokens"]
                or count * REQUEST_COST > Decimal(self.limits["max_provider_usage_usd"])):
            raise RuntimeError("Approved answer evaluation budget exhausted")
        self.attempts[role] += 1  # No refund after an ambiguous or failed HTTP request.

    def record(self, role, usage):
        prompt, completion = usage["prompt_tokens"], usage["completion_tokens"]
        if (type(prompt) is not int or type(completion) is not int
                or not 0 <= prompt <= MAX_INPUT_TOKENS or not 0 <= completion <= MAX_COMPLETION_TOKENS):
            raise RuntimeError("Provider usage did not match the approved token bounds")
        total = self.verified_usage[role]
        total[0] += prompt
        total[1] += completion


def open_provider_client(api_key):
    return httpx.Client(
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=30, follow_redirects=False, trust_env=False,
    )


@dataclass(frozen=True)
class BudgetedAnswerClient:
    transport: httpx.Client
    budget: AnswerBudget
    role: str
    model_name = MODEL

    def complete(self, messages):
        if (not messages or any(type(message) is not dict or set(message) != {"role", "content"}
                or message["role"] not in ("system", "user", "assistant")
                or type(message["content"]) is not str for message in messages)
                or sum(len(m["content"].encode("utf-8")) for m in messages) > MAX_MESSAGE_BYTES):
            raise RuntimeError("Answer evaluation prompt violates the text-only input limit")
        self.budget.reserve(self.role)
        try:
            response = self.transport.post(ENDPOINT, json={
                "model": MODEL, "messages": messages, "service_tier": "default",
                "reasoning_effort": "none", "max_completion_tokens": MAX_COMPLETION_TOKENS,
                "response_format": {"type": "json_object"}, "n": 1, "store": False,
            })
            response.raise_for_status()
            body = response.json()
            if (body["model"] != MODEL or body["service_tier"] != "default"
                    or len(body["choices"]) != 1):
                raise RuntimeError("Provider response did not match the approved model or service tier")
            self.budget.record(self.role, body["usage"])
            choice = body["choices"][0]
            content = choice["message"]["content"]
            if choice["finish_reason"] != "stop" or type(content) is not str:
                raise RuntimeError("Provider did not return a complete text answer")
            return content
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            raise RuntimeError("Answer evaluation provider request failed") from None
