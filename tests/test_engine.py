"""Checks for the parts of the discovery pipeline where a silent error would corrupt findings."""

import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.engine import browse, build, purge, tagging


class EvidenceTest(unittest.TestCase):
    def test_quote_must_appear_in_the_record(self):
        text = "We couldn’t settle up   until the trip ended."
        self.assertTrue(tagging.evidence_ok("couldn't settle up until", text))
        self.assertTrue(tagging.evidence_ok("We couldn't ... trip ended", text))
        self.assertFalse(tagging.evidence_ok("they refused to pay", text))
        self.assertFalse(tagging.evidence_ok("", text))


class ShorthandTest(unittest.TestCase):
    def test_list_form_uses_known_codes_and_quotes_the_record(self):
        book = tagging.load_codebook()
        for codes, _ in tagging.SHORTHAND.values():
            self.assertEqual(list(codes), list(book["fields"]))
            for field, value in codes.items():
                self.assertIn(value, book["fields"][field]["codes"])
        text = "Nice app. But now there is a limit of 3 expenses per day! Bye."
        quote = tagging.sentence_with(text, tagging.SHORTHAND["lim"][1])
        self.assertEqual(quote, "But now there is a limit of 3 expenses per day!")
        self.assertTrue(tagging.evidence_ok(quote, text))


class BrowseTest(unittest.TestCase):
    def rows(self):
        base = {"record_id": "a", "source": "youtube", "app": "", "community": "youtube", "title": "Trip vlog",
                "url": "https://www.youtube.com/watch?v=x&lc=y", "posted_at": "2025-03-01", "text": "Who Owes what",
                "translation": "", "gate": "pass", "setting": "trp", "stage": "chk", "driver": "mth"}
        repo = {**base, "record_id": "b", "source": "github", "community": "github:o/r", "title": "Bug",
                "url": "https://github.com/o/r/issues/1", "text": "=SUM(1)", "gate": "not_read", "driver": ""}
        return [browse.prepare(base), browse.prepare(repo)]

    def test_filters_and_search_must_all_match(self):
        rows = self.rows()
        self.assertEqual([r["record_id"] for r in browse.select(rows, {"q": "owes vlog", "year": "2025"})], ["a"])
        self.assertEqual(browse.select(rows, {"q": "owes", "source": "github"}), [])
        self.assertEqual([r["record_id"] for r in browse.select(rows, {"reason": "mth"})], ["a"])

    def test_a_place_is_the_thread_or_repository_with_its_link(self):
        video, repo = self.rows()
        self.assertEqual((video["place"], browse.place_link(video)), ("Trip vlog", "https://www.youtube.com/watch?v=x"))
        self.assertEqual((repo["place"], browse.place_link(repo)), ("o/r", "https://github.com/o/r"))
        self.assertEqual(browse.place_of({**repo, "community": "GitHub Issues: o/r"}), "o/r")

    def test_cited_records_come_back_in_the_order_cited(self):
        rows = [{**r, "evidence": "", "workaround": "", "need": "", "outcome": "", "money": ""} for r in self.rows()]
        with mock.patch.object(browse, "load", lambda: rows):
            self.assertEqual([r["id"] for r in browse.by_ids(["b", "missing", "a"])], ["b", "a"])

    def test_export_cannot_run_as_a_spreadsheet_formula(self):
        with mock.patch.object(browse, "load", self.rows):
            self.assertIn("'=SUM(1)", browse.export_csv({"status": "not_read"}))

    def test_page_takes_the_dashboard_styles_and_names(self):
        html = browse.page()
        self.assertNotIn("/*__", html)
        self.assertIn("const NAMES", html)
        self.assertIn(".masthead", html)


class DashboardTest(unittest.TestCase):
    def test_codebook_codes_all_have_a_dashboard_name(self):
        """A code added to the codebook must not reach the page as a bare abbreviation."""
        book = tagging.load_codebook()
        template = build.TEMPLATE.read_text(encoding="utf-8")
        names = template[template.index("const NAMES"):template.index("const name =")]
        for field in ("stage", "driver", "setting", "workaround", "need", "outcome", "channel"):
            block = re.search(rf"\b{field}: \{{(.*?)\}},?\n", names).group(1)
            missing = [c for c in book["fields"][field]["codes"] if c != "-" and not re.search(rf"\b{c}:", block)]
            self.assertEqual(missing, [], field)
        self.assertEqual(sorted(build.STAGES), sorted(book["fields"]["stage"]["codes"]))

    def test_packed_rows_decode_to_the_same_numbers(self):
        rows = [[0, 1, 2026, 1, 17, 0, 0, 17, 1, 0, 6, 7], [2, 9, 0, 0, 0, 9, 0, 0, 0, 2, 0, 0]]
        packed = build.pack_rows(rows)
        digits = [int(c, 36) for c in packed]
        decoded = [[v + build.YEAR_BASE if i == 2 and v else v for i, v in enumerate(digits[n:n + 12])]
                   for n in range(0, len(digits), 12)]
        self.assertEqual(decoded, rows)

    def test_quote_is_the_sentence_around_the_evidence(self):
        text = "Great app. We could not settle up   until the trip ended. Five stars."
        self.assertEqual(
            build.quote_window(text, "settle up until the trip"),
            ("… We could not ", "settle up until the trip", " ended."),
        )


class OutputSafetyTest(unittest.TestCase):
    def test_record_text_cannot_close_the_script_element(self):
        html = build.render({"records": [{"text": "</script><img src=x onerror=alert(1)>"}]})
        self.assertNotIn("</script><img", html)

    def test_spreadsheet_formulas_are_neutralised(self):
        self.assertEqual(build._safe_cell("=HYPERLINK(1)"), "'=HYPERLINK(1)")
        self.assertEqual(build._safe_cell("paid"), "paid")

    def test_only_web_links_are_kept(self):
        self.assertEqual(build._link("javascript:alert(1)"), "")


class PurgeTest(unittest.TestCase):
    def test_numbers_are_removed_from_tag_and_overlay_lines(self):
        text = "# c\ndefault: shared\nn: 1,2,3\nloan: 2,4\n4|frd|aft\n5|trp|log\n"
        self.assertEqual(
            purge._drop_numbers(text, {"2", "4"}), "# c\ndefault: shared\nn: 1,3\nloan: \n5|trp|log\n"
        )


class SiteDataTest(unittest.TestCase):
    def test_published_copy_has_no_bookkeeping_columns(self):
        columns = ["record_id", "title", "text", "translation", "gate", *build.PRIVATE_COLUMNS]
        rows = [{c: "x" for c in columns} | {"gate": "pass", "terms_risk": "breach_risk"}]
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder)
            with mock.patch.multiple(build, SITE_DIR=site, SITE_DB=site / "engine.db",
                                     SITE_DASHBOARD=site / "dashboard.html"):
                build.write_site_data(rows, columns, "<p>page</p>")
            db = sqlite3.connect(site / "engine.db")
            found = [row[1] for row in db.execute("PRAGMA table_info(records)")]
            db.close()
            self.assertEqual(found, ["record_id", "title", "text", "translation", "gate"])
            self.assertNotIn(b"breach_risk", (site / "engine.db").read_bytes())


if __name__ == "__main__":
    unittest.main()
