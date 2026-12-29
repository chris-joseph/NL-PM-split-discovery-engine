"""Checks that personal identifiers are removed from collected text."""

import unittest

from src.engine.redact import redact_pii


class TestRedaction(unittest.TestCase):
    def test_redacts_email_upi_phone_and_handle(self) -> None:
        raw = (
            "Contact me at rohit.sharma@gmail.com or pay rahul123@okhdfcbank "
            "or call +91 98765 43210 or DM @rohit_k for the Goa split."
        )
        redacted, counts = redact_pii(raw)
        for secret in ("rohit.sharma@gmail.com", "rahul123@okhdfcbank", "98765 43210", "@rohit_k"):
            self.assertNotIn(secret, redacted)
        for label in ("[EMAIL]", "[UPI_ID]", "[PHONE]", "[HANDLE]"):
            self.assertIn(label, redacted)
        self.assertEqual(counts, {"email": 1, "upi_id": 1, "phone": 1, "handle": 1})
        self.assertIn("for the Goa split.", redacted)

    def test_redacts_ten_digit_indian_mobile_and_ybl_upi(self) -> None:
        redacted, counts = redact_pii("Call 9811223344 or send to priya.m@ybl asap")
        self.assertNotIn("9811223344", redacted)
        self.assertNotIn("priya.m@ybl", redacted)
        self.assertEqual(counts["phone"], 1)
        self.assertEqual(counts["upi_id"], 1)


if __name__ == "__main__":
    unittest.main()
