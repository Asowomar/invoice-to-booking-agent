import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import agent

INVOICE = Path(__file__).with_name("sample_invoice.txt").read_text(encoding="utf-8")
ACCOUNTS = json.loads(Path(__file__).with_name("accounts.json").read_text(encoding="utf-8"))
TODAY = date(2026, 12, 18)

GOOD_ANSWER = json.dumps({
    "supplier": "Kantoorhuis Limburg B.V.",
    "invoice_number": "2026-1187",
    "invoice_date": "2026-12-01",
    "due_date": "2026-12-31",
    "lines": [
        {"description": "Office chairs", "account": "0210", "net": "1250.00",
         "vat_rate": 21, "vat": "262.50", "gross": "1512.50"},
        {"description": "Coffee", "account": "4210", "net": "40.00",
         "vat_rate": 9, "vat": "3.60", "gross": "43.60"},
    ],
})


def fake_llm(answer):
    return lambda prompt: answer


class AgentTests(unittest.TestCase):
    def run_agent(self, answer):
        with tempfile.TemporaryDirectory() as tmp:
            queue = Path(tmp) / "queue.jsonl"
            proposal = agent.run(INVOICE, ACCOUNTS, fake_llm(answer), queue, TODAY)
            record = json.loads(queue.read_text(encoding="utf-8").splitlines()[0])
        return proposal, record

    def test_correct_proposal_is_ready_for_review(self):
        proposal, record = self.run_agent(GOOD_ANSWER)
        self.assertEqual(proposal.issues, [])
        self.assertEqual(record["status"], "ready_for_review")

    def test_invented_amount_is_caught(self):
        answer = GOOD_ANSWER.replace("1250.00", "1205.00").replace("262.50", "253.05").replace("1512.50", "1458.05")
        proposal, _ = self.run_agent(answer)
        self.assertTrue(any("does not appear on the invoice" in i for i in proposal.issues))

    def test_wrong_vat_and_unknown_account_are_caught(self):
        answer = GOOD_ANSWER.replace('"vat_rate": 9', '"vat_rate": 6').replace('"4210"', '"9999"')
        proposal, record = self.run_agent(answer)
        self.assertTrue(any("not a Dutch rate" in i for i in proposal.issues))
        self.assertTrue(any("chart of accounts" in i for i in proposal.issues))
        self.assertEqual(record["status"], "needs_attention")

    def test_dates_are_checked(self):
        answer = GOOD_ANSWER.replace("2026-12-31", "2026-11-01")
        proposal, _ = self.run_agent(answer)
        self.assertIn("due date is before the invoice date", proposal.issues)

    def test_garbage_answer_goes_to_queue_with_issue(self):
        proposal, record = self.run_agent("Sorry, I cannot read this invoice.")
        self.assertEqual(record["status"], "needs_attention")
        self.assertTrue(proposal.issues[0].startswith("could not read model answer"))

    def test_dutch_amount_notation(self):
        self.assertIn(agent.to_decimal("1512.50"), agent.amounts_in_text("Totaal € 1.512,50"))


if __name__ == "__main__":
    unittest.main()
