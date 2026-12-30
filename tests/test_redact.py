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

    def test_redacts_names_stuck_to_other_text_and_in_profile_links(self) -> None:
        for raw, secret in (("@ravi123भाई मै", "ravi123"), ("@王小-TEAM hello", "王小"), ("@90daysman I paid", "90days"),
                            ("posted by u/Rent_Guy on r/x", "Rent_Guy"), ("[Mike](https://lemmy.x/u/mikey)", "mike"),
                            ("see linkedin.com/in/jane-doe-12 now", "jane-doe")):
            self.assertNotIn(secret.lower(), redact_pii(raw)[0].lower(), raw)

    def test_redacts_addresses_and_passwords_pasted_from_logs(self) -> None:
        for raw, secret in (('"remoteAddr":"91.20.30.40"', "91.20"), ("from 204.7.6.5 by admin", "204.7"),
                            ('POSTGRES_PASSWORD="Hunter2222"', "Hunter2222")):
            self.assertNotIn(secret, redact_pii(raw)[0], raw)

    def test_leaves_numbers_that_are_not_people(self) -> None:
        for raw in ("Nextcloud 31.0.9.1 and Chrome/150.0.0.0", "@1000 subscribers", "left a @$20 bill"):
            self.assertEqual(redact_pii(raw)[0], raw)


if __name__ == "__main__":
    unittest.main()
