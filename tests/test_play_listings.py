import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call

script = Path(__file__).resolve().parents[1] / "play-listings/listings.py"
spec = importlib.util.spec_from_file_location("listings", script)
listings = importlib.util.module_from_spec(spec)
spec.loader.exec_module(listings)

TEXT = {"title": "ConnectBot", "shortDescription": "SSH", "fullDescription": "FIDO2\nUSB"}
CURRENT = dict(TEXT, language="en-US", video="preserve")
OLD = dict(CURRENT, fullDescription="SSH")


class ListingFiles(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "listings"
        self.locale = self.root / "en-US"
        self.locale.mkdir(parents=True)
        for field, (name, _) in listings.FIELDS.items():
            (self.locale / name).write_text(TEXT[field] + "\n")

    def test_valid_files(self):
        self.assertEqual(listings.load(self.root), {"en-US": TEXT})

    def test_invalid_files(self):
        for name, limit in listings.FIELDS.values():
            path = self.locale / name
            original = path.read_text()
            for invalid in (" ", "x" * (limit + 1), "a\x00b"):
                path.write_text(invalid)
                with self.assertRaises(ValueError):
                    listings.load(self.root)
            path.unlink()
            with self.assertRaises(ValueError):
                listings.load(self.root)
            path.write_text(original)

    def test_rejects_symlink(self):
        path = self.locale / "title.txt"
        path.unlink()
        path.symlink_to("short-description.txt")
        with self.assertRaises(ValueError):
            listings.load(self.root)

    def test_invalid_locale(self):
        (self.root / "en_US").mkdir()
        with self.assertRaises(ValueError):
            listings.load(self.root)


class PlayEdits(unittest.TestCase):
    def setUp(self):
        self.local = {"en-US": TEXT}
        self.api = Mock()
        self.api.return_value = {"id": "123", "listings": [OLD, dict(CURRENT, language="ar")]}

    def preview(self):
        changes, digest = listings.sync(self.local, False, None, self.api)
        self.assertEqual(self.api.call_args_list, [
            call("POST", "", {}), call("GET", "/123/listings"), call("DELETE", "/123")])
        self.api.reset_mock()
        return changes, digest

    def test_preview_escapes_text(self):
        self.local["en-US"] = dict(TEXT, title="<script>")
        changes, _ = self.preview()
        self.assertIn("&lt;script&gt;", listings.describe(changes))

    def test_only_changed_fields_and_new_locales(self):
        self.local["es-419"] = TEXT
        _, digest = self.preview()
        listings.sync(self.local, True, digest, self.api)
        self.assertEqual(self.api.call_args_list, [
            call("POST", "", {}), call("GET", "/123/listings"),
            call("PATCH", "/123/listings/en-US", {"fullDescription": TEXT["fullDescription"]}),
            call("PUT", "/123/listings/es-419", TEXT),
            call("POST", "/123:validate"),
            call("POST", "/123:commit?changesInReviewBehavior=ERROR_IF_IN_REVIEW")])

    def test_no_changes(self):
        self.api.return_value["listings"] = [CURRENT]
        changes, _ = self.preview()
        self.assertFalse(changes)

    def test_changed_remote_requires_fresh_preview(self):
        _, digest = self.preview()
        self.api.return_value["listings"] = [dict(OLD, title="new title")]
        with self.assertRaisesRegex(ValueError, "differ"):
            listings.sync(self.local, True, digest, self.api)
        self.assertEqual(self.api.call_count, 3)
        self.assertEqual(self.api.call_args, call("DELETE", "/123"))

    def test_failed_edits_discarded_without_retry(self):
        _, digest = self.preview()
        for failure in ("PATCH", ":validate", ":commit"):
            with self.subTest(failure=failure):
                def respond(method, path, body=None):
                    if failure in method + path:
                        raise RuntimeError("Play refused edit")
                    return self.api.return_value
                self.api.reset_mock()
                self.api.side_effect = respond
                with self.assertRaisesRegex(RuntimeError, "refused"):
                    listings.sync(self.local, True, digest, self.api)
                self.assertEqual(self.api.call_args, call("DELETE", "/123"))
                self.assertEqual(sum(failure in str(c) for c in self.api.call_args_list), 1)
                self.assertEqual(sum(":commit" in str(c) for c in self.api.call_args_list),
                                 int(failure == ":commit"))
