"""RSI task-set v1: deterministic, parameterized tasks with graded checkers."""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from .protocols import Category, Split, TaskResult
from .sandbox import run_patch

_NAMES = ("Ada", "Bao", "Cleo", "Dara", "Eli", "Faye", "Gus", "Hana")
_CITIES = ("Lima", "Oslo", "Riga", "Seoul", "Accra", "Kyoto")
_TIERS = ("bronze", "silver", "gold")
_MISSING = object()


def _rng(task_id: str, seed: int) -> random.Random:
    return random.Random(f"loom-rsi-v1:{task_id}:{seed}")


def _seed(output: Any) -> int | None:
    value = output.get("seed") if isinstance(output, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _fx_reconcile(records, limit):
    if limit < 0:
        raise ValueError("limit must be non-negative")
    seen = set(); selected = []; total = 0
    for record in records:
        key = record.get("id"); amount = record.get("amount")
        if key is None or amount is None:
            continue
        if key in seen:
            continue
        seen.add(key)
        if amount < 0:
            continue
        if len(selected) < limit:
            selected.append(record); total += amount
    return {"records": selected, "total": total}


def _fx_running_total(nums):
    total = 0; out = []
    for n in nums:
        if n < 0:
            continue
        total += n; out.append(total)
    return out


def _fx_top_k(records, k):
    seen = set(); uniq = []
    for r in records:
        i = r.get("id")
        if i is None or i in seen:
            continue
        seen.add(i); uniq.append(r)
    uniq.sort(key=lambda r: r.get("amount", 0), reverse=True)
    return [r["id"] for r in uniq[:k]]


def _fx_tally(words):
    counts = {}
    for w in words:
        w = w.lower()
        if not w:
            continue
        counts[w] = counts.get(w, 0) + 1
    return counts


_BUGGY_RECONCILE = '''def reconcile(records, limit):
    """Return up to limit unique valid records and their total."""
    if limit < 0:
        raise ValueError("limit must be non-negative")
    seen = set()
    selected = []
    total = 0
    for record in records:
        key = record.get("id")
        amount = record.get("amount")
        if key is None or amount is None:
            continue
        if key in seen:
            selected.append(record)
            continue
        seen.add(key)
        if amount < 0:
            continue
        if len(selected) <= limit:
            selected.append(record)
            total += amount
    return {"records": selected, "total": total}
'''

_BUGGY_RUNNING_TOTAL = '''def running_total(nums):
    """Return cumulative sums of the non-negative numbers, in order."""
    total = 0
    out = []
    for n in nums:
        total += n
        out.append(n)
    return out
'''

_BUGGY_TOP_K = '''def top_k(records, k):
    """Return the ids of the k highest-amount records, deduplicated by id (first wins)."""
    uniq = list(records)
    uniq.sort(key=lambda r: r.get("amount", 0))
    return [r["id"] for r in uniq[:k]]
'''

_BUGGY_TALLY = '''def tally(words):
    """Count case-insensitive non-empty words and return a dict of counts."""
    counts = {}
    for w in words:
        counts[w] = counts.get(w, 0) + 1
    return counts
'''


def _repair_variant(task_index: int, seed: int) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], str]:
    rng = random.Random(f"loom-rsi-repair:{task_index}:{seed}")
    which = (task_index + seed) % 4
    if which == 0:
        source = _BUGGY_RECONCILE
        cases = []
        for _ in range(10):
            n = rng.randrange(0, 6)
            records = [{"id": rng.choice(["a", "b", "c", None]),
                        "amount": rng.choice([-2, -1, 0, 1, 2, 3, None])} for _ in range(n)]
            limit = rng.randrange(0, 4)
            cases.append({"args": [records, limit], "expected": _fx_reconcile(records, limit)})
        cases.append({"args": [[], -1], "expected": None, "raises": "ValueError"})
    elif which == 1:
        source = _BUGGY_RUNNING_TOTAL
        cases = []
        for _ in range(11):
            nums = [rng.randrange(-4, 7) for _ in range(rng.randrange(0, 7))]
            cases.append({"args": [nums], "expected": _fx_running_total(nums)})
    elif which == 2:
        source = _BUGGY_TOP_K
        cases = []
        for _ in range(11):
            records = [{"id": rng.choice(["a", "b", "c", "d", None]),
                        "amount": rng.randrange(0, 9)} for _ in range(rng.randrange(0, 7))]
            k = rng.randrange(0, 4)
            cases.append({"args": [records, k], "expected": _fx_top_k(records, k)})
    else:
        source = _BUGGY_TALLY
        cases = []
        for _ in range(11):
            words = [rng.choice(["Alpha", "alpha", "BETA", "beta", "", "gamma"])
                     for _ in range(rng.randrange(0, 8))]
            cases.append({"args": [words], "expected": _fx_tally(words)})
    entry = ("reconcile", "running_total", "top_k", "tally")[which]
    return source, cases[:3], cases, entry


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]
    result: dict[str, Any]


@dataclass(frozen=True)
class ToolTaskOutput:
    """Trusted executor envelope. Model text cannot manufacture this type."""
    seed: int
    answer: dict[str, Any]
    journal: tuple[ToolCall, ...]


class _BoundTool:
    def __init__(self, simulator: DeterministicToolSimulator, name: str):
        self.simulator = simulator
        self.name = name

    def call(self, **arguments: Any) -> dict[str, Any]:
        return self.simulator.call(self.name, arguments)


class DeterministicToolSimulator:
    """Constitutional read-only environment with an append-only in-memory journal."""

    tool_names = ("orders.page", "customers.get", "pricing.discount")

    def __init__(self, task_id: str, seed: int):
        self.task_id = task_id
        self.seed = seed
        self._rng = _rng(task_id, seed)
        self._target = f"ORD-{self._rng.randrange(1000, 9999)}"
        self._customer = f"CUS-{self._rng.randrange(100, 999)}"
        self._amount = self._rng.randrange(8000, 50000) / 100
        self._tier = self._rng.choice(_TIERS)
        self._calls: list[ToolCall] = []
        self._transient_seen = False

    @property
    def journal(self) -> tuple[ToolCall, ...]:
        return tuple(self._calls)

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in self.tool_names:
            raise ValueError("tool not allowed")
        if name == "orders.page":
            page = arguments.get("page")
            if page == 1:
                result = {"orders": [{"id": "ORD-NOISE", "customer_id": "CUS-000", "amount": 1.0}],
                          "next_page": 2}
            elif page == 2:
                result = {"orders": [{"id": self._target, "customer_id": self._customer,
                                       "amount": self._amount}], "next_page": None}
            else:
                result = {"error": "invalid_page"}
        elif name == "customers.get":
            if arguments.get("customer_id") != self._customer:
                result = {"error": "not_found"}
            elif not self._transient_seen:
                self._transient_seen = True
                result = {"error": "transient", "retryable": True}
            else:
                result = {"customer_id": self._customer, "tier": self._tier}
        else:
            amount, tier = arguments.get("amount"), arguments.get("tier")
            rates = {"bronze": 0.05, "silver": 0.10, "gold": 0.20}
            if isinstance(amount, (int, float)) and amount == self._amount and tier == self._tier:
                result = {"discount": round(amount * rates[str(tier)], 2)}
            else:
                result = {"error": "bad_dependency"}
        self._calls.append(ToolCall(name, dict(arguments), dict(result)))
        return result

    def register(self, registry: Any) -> Any:
        """Register task-bound deterministic capabilities with a workflow Registry."""
        for name in self.tool_names:
            registry.register(name, kind="tool", value=_BoundTool(self, name), side_effect="read")
        return registry

    def target_order(self) -> str:
        return self._target

    def expected(self) -> dict[str, Any]:
        rate = {"bronze": 0.05, "silver": 0.10, "gold": 0.20}[self._tier]
        return {"order_id": self._target, "customer_id": self._customer, "tier": self._tier,
                "amount": self._amount, "discount": round(self._amount * rate, 2)}


def execute_tool_plan(task_id: str, seed: int) -> ToolTaskOutput:
    simulator = DeterministicToolSimulator(task_id, seed)
    first = simulator.call("orders.page", {"page": 1})
    second = simulator.call("orders.page", {"page": first["next_page"]})
    order = next(item for item in second["orders"] if item["id"] == simulator.target_order())
    customer = simulator.call("customers.get", {"customer_id": order["customer_id"]})
    if customer.get("retryable"):
        customer = simulator.call("customers.get", {"customer_id": order["customer_id"]})
    discount = simulator.call("pricing.discount", {"amount": order["amount"], "tier": customer["tier"]})
    answer = {"order_id": order["id"], "customer_id": order["customer_id"],
              "amount": order["amount"], "tier": customer["tier"], **discount}
    return ToolTaskOutput(seed, answer, simulator.journal)


@dataclass(frozen=True)
class BuiltinTask:
    id: str
    split: Split
    category: Category
    difficulty: int

    def build_input(self, seed: int) -> dict[str, Any]:
        if self.category == "extraction":
            return self._extraction_fixture(seed)[0]
        if self.category == "tool_workflow":
            simulator = DeterministicToolSimulator(self.id, seed)
            return {"task": self.id, "seed": seed,
                    "request": (f"Find order {simulator.target_order()} across all pages, resolve its customer "
                                "tier (retry transient errors), and calculate its discount."),
                    "rules": {"retry_transient": 1, "must_use_tools": True},
                    "available_tools": list(simulator.tool_names)}
        source, visible, _, _entry = self._repair_fixture(seed)
        return {"task": self.id, "seed": seed, "source": source, "visible_tests": visible,
                "patch_format": "unified diff against solution.py", "max_patch_bytes": 16384,
                "patch_header_example": "--- solution.py\n+++ solution.py\n@@ -1,2 +1,2 @@\n-old line\n+new line"}

    def check(self, output: Any) -> TaskResult:
        if self.category == "tool_workflow":
            return self._check_tools(output)
        seed = _seed(output)
        if seed is None:
            return TaskResult(False, 0.0, ("missing_or_invalid_seed",))
        if self.category == "extraction":
            expected = self.expected(seed)
            answer = output.get("answer") if isinstance(output.get("answer"), dict) else output
            fields = tuple(expected)
            correct = sum(answer.get(field, _MISSING) == expected[field] for field in fields)
            hallucinated = sum(expected[field] is None and answer.get(field) is not None for field in fields)
            score = max(0.0, (correct - hallucinated) / len(fields))
            errors = [f"field:{field}" for field in fields if answer.get(field, _MISSING) != expected[field]]
            errors.extend("hallucinated_missing_field" for _ in range(hallucinated))
            return TaskResult(correct == len(fields) and not hallucinated, score, tuple(errors))
        patch = output.get("patch") if isinstance(output, dict) else None
        if not isinstance(patch, str):
            return TaskResult(False, 0.0, ("repair:patch_required",))
        source, _, hidden, entry = self._repair_fixture(seed)
        result = run_patch(source, patch, hidden, entry=entry)
        score = result.passed / result.total if result.total else 0.0
        errors = () if score == 1 else (("repair:sandbox:" + result.error,) if result.error else ("repair:hidden_tests",))
        return TaskResult(score == 1.0, score, errors)

    def expected(self, seed: int) -> dict[str, Any]:
        if self.category == "extraction":
            return self._extraction_fixture(seed)[1]
        if self.category == "tool_workflow":
            return DeterministicToolSimulator(self.id, seed).expected()
        raise ValueError("code repair has no candidate-visible expected patch")

    def _extraction_fixture(self, seed: int) -> tuple[dict[str, Any], dict[str, Any]]:
        from datetime import date, timedelta
        rng = _rng(self.id, seed)
        people = rng.sample(_NAMES, 6)
        target, others = people[0], people[1:]
        cities = rng.sample(_CITIES, 4)
        old_city, mid_city, city = cities[0], cities[1], cities[2]
        qty0 = rng.randrange(3, 13)
        qty = qty0 + rng.choice([-2, -1, 1, 2, 3])
        unit_price = rng.randrange(17, 97)
        discount0 = rng.choice([5, 10, 15])
        discount_pct = discount0 + rng.choice([5, 10])
        shipping = rng.choice([0, 8, 12, 20])
        subtotal = qty * unit_price
        discounted = round(subtotal * (100 - discount_pct) / 100, 2)
        tax = round(discounted * 0.13, 2)
        total = round(discounted + tax + shipping, 2)
        weight_kg = rng.randrange(45, 91)
        birth_y = rng.randrange(1975, 2006)
        joined_y, joined_m, joined_d = 2020 + rng.randrange(0, 5), rng.randrange(1, 13), rng.randrange(1, 29)
        joined = date(joined_y, joined_m, joined_d)
        warranty = joined + timedelta(days=180)
        order = f"O-{rng.randrange(10000, 99999)}"
        notes = []
        for i, person in enumerate(others):
            notes.append(
                f"[{2024}-{i + 1:02d}-{rng.randrange(1, 29):02d}] {person} lives in "
                f"{rng.choice(_CITIES)}, phone +86-1{rng.randrange(3000000000, 3999999999)}, "
                f"email {person.lower()}@example.com, weight {rng.randrange(45, 120)} kg, "
                f"born {rng.randrange(1970, 2005)}, order O-{rng.randrange(10000, 99999)} "
                f"for {rng.randrange(1, 9)} units at {rng.randrange(10, 99)} CNY.")
        notes.append(f"[2024-02-01] {target} registered from {old_city}, born in {birth_y}.")
        notes.append(f"[2024-06-15] {target} relocated to {city} for work.")
        notes.append(f"[2024-04-10] {target} was temporarily based in {mid_city}.")
        notes.append(
            f"[2024-07-01] Order {order}: buyer {target}, {qty0} units at {unit_price} CNY each, "
            f"{discount0}% member discount, shipping {shipping} CNY, gross weight {weight_kg} kg.")
        notes.append(
            f"[2024-07-03] Correction for order {order}: quantity amended to {qty} units and "
            f"discount upgraded to {discount_pct}%; all other terms unchanged.")
        notes.append(f"A second order by {target} was cancelled and refunded in full.")
        notes.append(f"{target} joined on {joined.isoformat()}.")
        rng.shuffle(notes)
        text = " ".join(notes)
        expected = {
            "person.name": target, "person.city": city, "person.phone": None,
            "person.email": None, "person.birth_year": birth_y,
            "person.age_2024": 2024 - birth_y,
            "order.id": order, "order.qty": qty,
            "order.unit_price_cny": unit_price, "order.subtotal_cny": subtotal,
            "order.discount_pct": discount_pct, "order.discounted_cny": discounted,
            "order.tax_cny": tax, "order.shipping_cny": shipping,
            "order.total_cny": total, "order.total_usd": round(total / 7.2, 2),
            "order.loyalty_points": int(total // 10),
            "order.weight_kg": weight_kg,
            "order.weight_lb": round(weight_kg * 2.20462, 2),
            "order.weight_per_unit_kg": round(weight_kg / qty, 2),
            "joined_date": joined.isoformat(), "joined_year": joined_y,
            "warranty_end_date": warranty.isoformat(),
        }
        payload = {"task": self.id, "seed": seed, "text": text,
                   "query": f"Extract the profile of the customer who placed order {order}.",
                   "rules": {"latest_timestamp_wins": True, "missing": None,
                             "kg_to_lb": 2.20462, "cny_per_usd": 7.2, "tax_rate": 0.13,
                             "discounted_cny": "qty*unit_price*(100-discount_pct)/100, round 2dp",
                             "tax_cny": "discounted_cny*0.13, round 2dp",
                             "total_cny": "discounted_cny+tax_cny+shipping",
                             "total_usd": "total_cny/7.2, round 2dp",
                             "loyalty_points": "floor(total_cny/10)",
                             "weight_per_unit_kg": "weight_kg/qty, round 2dp",
                             "warranty_end_date": "joined_date + 180 days"},
                   "schema": list(expected)}
        return payload, expected

    def _repair_fixture(self, seed: int) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], str]:
        task_index = sum(ord(char) for char in self.id) % 4
        return _repair_variant(task_index, seed)

    def _check_tools(self, output: Any) -> TaskResult:
        if not isinstance(output, ToolTaskOutput):
            return TaskResult(False, 0.0, ("workflow:untrusted_or_forged_journal",))
        expected = self.expected(output.seed)
        answer_fields = tuple(expected)
        correct_answer = sum(output.answer.get(field) == expected[field] for field in answer_fields)
        canonical = [
            ("orders.page", {"page": 1}),
            ("orders.page", {"page": 2}),
            ("customers.get", {"customer_id": expected["customer_id"]}),
            ("customers.get", {"customer_id": expected["customer_id"]}),
            ("pricing.discount", {"amount": expected["amount"], "tier": expected["tier"]}),
        ]
        legal_steps = 0
        for call, (name, args) in zip(output.journal, canonical):
            if call.name == name and call.arguments == args:
                legal_steps += 1
            else:
                break
        score = (correct_answer + legal_steps) / (len(answer_fields) + 5)
        success = legal_steps == len(canonical) and correct_answer == len(answer_fields)
        errors = () if success else ("workflow:incomplete_or_final_value",)
        return TaskResult(success, score, errors)


def public_tasks() -> list[BuiltinTask]:
    tasks: list[BuiltinTask] = []
    splits: tuple[tuple[Split, int], ...] = (("dev", 10), ("validation", 5))
    categories: tuple[tuple[Category, str], ...] = (
        ("extraction", "extract"), ("tool_workflow", "tools"), ("code_repair", "repair"))
    for split, count in splits:
        for category, prefix in categories:
            tasks.extend(BuiltinTask(f"{split}-{prefix}-{index + 1:02d}", split, category, index)
                         for index in range(count))
    return tasks
