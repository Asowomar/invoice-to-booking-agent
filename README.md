# invoice-to-booking-agent

A small, readable template for an AI agent that turns a purchase invoice into a booking proposal, checks it with plain code and puts it in a review queue. The model proposes, the code checks, a person approves. Nothing is posted to the books automatically.

I build agents like this for accounting firms and SMEs in the Netherlands. In real projects they prepare bookings for Exact Online, Moneybird, SnelStart, e-Boekhouden and AccountView. This repo strips that down to the core idea, so you can read it in ten minutes and adapt it.

## Why the checks matter more than the model

A language model reads invoices well, but it will sometimes swap two digits, pick a VAT rate that does not exist or invent an account. In bookkeeping that is not acceptable, so every proposal goes through checks that do not depend on the model:

- net + VAT = gross, per line
- the VAT amount matches the VAT rate, and the rate is a Dutch rate (0, 9 or 21%)
- every amount in the proposal is actually printed on the invoice
- the total appears on the invoice
- the ledger account exists in your chart of accounts
- the invoice date is not in the future and the due date is not before it

A proposal with no issues gets status `ready_for_review`. Anything else gets `needs_attention`, with the reasons listed. Both end up in `review_queue.jsonl` for a person to approve. If you want to know more about where agents fit in a bookkeeping process, I wrote about it on my site: [what an AI agent takes over in bookkeeping](https://omar-consulting.nl/ai-in-de-boekhouding/) (Dutch).

## Local models first

The agent talks to any OpenAI-compatible endpoint. By default that is a local [Ollama](https://ollama.com) server, so invoices never leave your own hardware. That matters for client data under the GDPR. A model tuned for one domain, like Dutch purchase invoices, does this job as well as the large cloud models.

```bash
# local (default): Ollama on localhost
ollama pull qwen2.5:14b
python agent.py sample_invoice.txt --accounts accounts.json

# any other OpenAI-compatible endpoint
export LLM_BASE_URL=https://api.example.com/v1
export LLM_MODEL=your-model
export LLM_API_KEY=...
python agent.py sample_invoice.txt
```

No dependencies beyond the Python standard library (3.10+).

## Run the tests

```bash
python -m unittest -v
```

The tests use a fake model, so they run without any LLM. They cover a correct proposal, an invented amount, a wrong VAT rate, an unknown account, impossible dates and an answer that is not JSON at all.

## Adapting it

- Put your own chart of accounts in `accounts.json`.
- Feed it text from your PDF or OCR step (for example `pdftotext`).
- Replace `to_review_queue` with a call that creates a draft booking in your accounting package, and keep the human approval step.
- Add checks for your own rules: supplier-specific accounts, reverse-charge VAT, duplicate invoice numbers.

## License

MIT. Use it, change it, ship it.

---

Made by Asow Omar, [Omar Consulting](https://omar-consulting.nl) in Urmond (NL): AI training and AI implementation for SMEs.
