"""Invoice-to-booking agent.

Reads a purchase invoice (plain text), asks an LLM for a booking proposal,
checks that proposal with plain code, and puts it in a review queue.
The LLM proposes; the code checks; a human approves. Nothing is posted
to the books automatically.

Works with any OpenAI-compatible chat endpoint, including local models
(Ollama, vLLM, LM Studio), so invoices never have to leave your own hardware.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

ALLOWED_VAT_RATES = {Decimal("0"), Decimal("9"), Decimal("21")}  # Dutch VAT rates
CENT = Decimal("0.01")

PROMPT = """You are a bookkeeping assistant. Read the purchase invoice below and
return ONLY a JSON object with these keys:
supplier, invoice_number, invoice_date (YYYY-MM-DD), due_date (YYYY-MM-DD or null),
lines: a list of {{description, account, net, vat_rate, vat, gross}}.
Choose each account from this chart of accounts: {accounts}
Use the amounts exactly as they appear on the invoice.

INVOICE:
{invoice}"""


@dataclass
class Line:
    description: str
    account: str
    net: Decimal
    vat_rate: Decimal
    vat: Decimal
    gross: Decimal


@dataclass
class Proposal:
    supplier: str
    invoice_number: str
    invoice_date: str
    due_date: str | None
    lines: list[Line]
    issues: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        return "ready_for_review" if not self.issues else "needs_attention"


def to_decimal(value) -> Decimal:
    try:
        return Decimal(str(value).replace(",", ".")).quantize(CENT)
    except (InvalidOperation, ValueError):
        raise ValueError(f"not an amount: {value!r}")


def parse_proposal(raw: str) -> Proposal:
    """Turn the model's JSON answer into a Proposal (tolerates code fences)."""
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        raise ValueError("model did not return JSON")
    data = json.loads(match.group(0))
    lines = [
        Line(
            description=str(item.get("description", "")),
            account=str(item.get("account", "")),
            net=to_decimal(item["net"]),
            vat_rate=Decimal(str(item["vat_rate"])),
            vat=to_decimal(item["vat"]),
            gross=to_decimal(item["gross"]),
        )
        for item in data.get("lines", [])
    ]
    return Proposal(
        supplier=str(data.get("supplier", "")),
        invoice_number=str(data.get("invoice_number", "")),
        invoice_date=str(data.get("invoice_date", "")),
        due_date=data.get("due_date"),
        lines=lines,
    )


def amounts_in_text(text: str) -> set[Decimal]:
    """Every amount printed on the invoice, e.g. 1.234,56 / 1234.56 / 99,00."""
    found = set()
    for token in re.findall(r"\d[\d.,]*\d|\d", text):
        if "," in token:  # Dutch notation: dots for thousands, comma for cents
            token = token.replace(".", "").replace(",", ".")
        try:
            found.add(Decimal(token).quantize(CENT))
        except InvalidOperation:
            continue
    return found


def check(proposal: Proposal, invoice_text: str, accounts: dict[str, str],
          today: date | None = None) -> Proposal:
    """Plain-code checks. The model is never trusted on its own."""
    today = today or date.today()
    issues = proposal.issues
    printed = amounts_in_text(invoice_text)

    if not proposal.lines:
        issues.append("no booking lines")
    for i, line in enumerate(proposal.lines, start=1):
        if line.account not in accounts:
            issues.append(f"line {i}: account {line.account} is not in the chart of accounts")
        if line.vat_rate not in ALLOWED_VAT_RATES:
            issues.append(f"line {i}: VAT rate {line.vat_rate}% is not a Dutch rate")
        if line.net + line.vat != line.gross:
            issues.append(f"line {i}: net {line.net} + VAT {line.vat} != gross {line.gross}")
        expected_vat = (line.net * line.vat_rate / 100).quantize(CENT)
        if abs(expected_vat - line.vat) > CENT:
            issues.append(f"line {i}: VAT {line.vat} does not match {line.vat_rate}% of {line.net}")
        for name in ("net", "gross"):
            amount = getattr(line, name)
            if amount not in printed:
                issues.append(f"line {i}: {name} {amount} does not appear on the invoice")

    total_gross = sum((l.gross for l in proposal.lines), Decimal("0"))
    if proposal.lines and total_gross not in printed:
        issues.append(f"total {total_gross} does not appear on the invoice")

    try:
        invoice_day = date.fromisoformat(proposal.invoice_date)
        if invoice_day > today:
            issues.append("invoice date is in the future")
        if proposal.due_date and date.fromisoformat(proposal.due_date) < invoice_day:
            issues.append("due date is before the invoice date")
    except ValueError:
        issues.append(f"invalid date: {proposal.invoice_date!r} / {proposal.due_date!r}")
    return proposal


def openai_compatible_llm(prompt: str) -> str:
    """Call any OpenAI-compatible endpoint. Defaults to a local Ollama server."""
    base = os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1")
    body = json.dumps({
        "model": os.environ.get("LLM_MODEL", "qwen2.5:14b"),
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
    }).encode()
    request = urllib.request.Request(
        f"{base}/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {os.environ.get('LLM_API_KEY', 'local')}"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)["choices"][0]["message"]["content"]


def to_review_queue(proposal: Proposal, queue: Path) -> None:
    record = asdict(proposal) | {"status": proposal.status}
    with queue.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, default=str, ensure_ascii=False) + "\n")


def run(invoice_text: str, accounts: dict[str, str], llm: Callable[[str], str],
        queue: Path, today: date | None = None) -> Proposal:
    prompt = PROMPT.format(accounts=json.dumps(accounts, ensure_ascii=False),
                           invoice=invoice_text)
    try:
        proposal = parse_proposal(llm(prompt))
    except (ValueError, KeyError) as exc:
        proposal = Proposal("", "", "", None, [], issues=[f"could not read model answer: {exc}"])
    check(proposal, invoice_text, accounts, today)
    to_review_queue(proposal, queue)
    return proposal


def main() -> None:
    parser = argparse.ArgumentParser(description="Propose a booking for a purchase invoice.")
    parser.add_argument("invoice", type=Path, help="invoice as plain text")
    parser.add_argument("--accounts", type=Path, default=Path("accounts.json"))
    parser.add_argument("--queue", type=Path, default=Path("review_queue.jsonl"))
    args = parser.parse_args()
    accounts = json.loads(args.accounts.read_text(encoding="utf-8"))
    proposal = run(args.invoice.read_text(encoding="utf-8"), accounts,
                   openai_compatible_llm, args.queue)
    print(f"{proposal.status}: {proposal.supplier} {proposal.invoice_number}")
    for issue in proposal.issues:
        print(f"  - {issue}")


if __name__ == "__main__":
    main()
