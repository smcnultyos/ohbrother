"""Tests for address parsing, formatting, and rendering."""

import sys
import unittest
from io import StringIO
from unittest.mock import patch

from PIL import ImageOps

from ohbrother.address import format_address, looks_like_address
from ohbrother.render import label_dims, render_address, render_text


class TestFormatAddress(unittest.TestCase):

    def test_recipient_street_city_state_zip(self):
        result = format_address("jane smith 123 main st springfield il 62701")
        lines = result.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn("Jane Smith", lines[0])
        self.assertIn("123", lines[1])
        self.assertIn("Main", lines[1])
        self.assertIn("62701", lines[2])

    def test_no_recipient(self):
        result = format_address("123 main st springfield il 62701")
        lines = result.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("123", lines[0])
        self.assertIn("Springfield", lines[1])

    def test_no_zip(self):
        result = format_address("jane smith 123 main st springfield il")
        lines = result.splitlines()
        self.assertIn("Jane Smith", lines[0])
        self.assertIn("Springfield", lines[-1])
        self.assertNotIn("None", result)

    def test_all_caps_input_is_title_cased(self):
        result = format_address("123 MAIN ST SPRINGFIELD IL 62701")
        self.assertIn("Main", result)
        self.assertIn("Springfield", result)
        self.assertNotIn("MAIN", result)
        self.assertNotIn("SPRINGFIELD", result)

    def test_state_abbreviation_uppercased(self):
        result = format_address("123 main st springfield il 62701")
        self.assertIn("IL", result)

    def test_long_state_name_title_cased(self):
        result = format_address("123 main st springfield illinois 62701")
        self.assertIn("Illinois", result)
        self.assertNotIn("ILLINOIS", result)

    def test_occupancy_included(self):
        result = format_address("john doe 456 oak ave apt 3b chicago il 60601")
        self.assertIn("Apt", result)
        self.assertIn("3B", result)

    def test_subaddress_included(self):
        # usaddress tags these as Subaddress*, not Occupancy*.
        result = format_address("jane smith 12 oak street apartment 1204 denver co 80202")
        self.assertIn("12 Oak Street Apartment 1204", result.splitlines())
        result = format_address("acme corp 1 elm dr building 4 austin tx 78701")
        self.assertIn("Building 4", result)

    def test_country_is_last_line(self):
        result = format_address("jane smith 123 main st springfield il 62701 usa")
        self.assertEqual(result.splitlines()[-1], "USA")

    def test_unhandled_part_raises_instead_of_being_dropped(self):
        tagged = {"AddressNumber": "1", "StreetName": "elm", "LandmarkName": "city hall"}
        with patch("usaddress.tag", return_value=(tagged, "Street Address")):
            with self.assertRaisesRegex(ValueError, "city hall"):
                format_address("city hall 1 elm")

    def test_unparseable_raises_value_error(self):
        with self.assertRaises(ValueError):
            format_address("the quick brown fox jumps over the lazy dog")

    def test_output_has_no_none_tokens(self):
        result = format_address("123 main st springfield il 62701")
        self.assertNotIn("None", result)


class TestLooksLikeAddress(unittest.TestCase):

    def test_street_address_returns_true(self):
        self.assertTrue(looks_like_address("123 main st springfield il 62701"))

    def test_street_address_with_name_returns_true(self):
        self.assertTrue(looks_like_address("jane smith 123 main st springfield il"))

    def test_plain_sentence_returns_false(self):
        self.assertFalse(looks_like_address("the quick brown fox jumps over the lazy dog"))

    def test_empty_string_returns_false(self):
        self.assertFalse(looks_like_address(""))

    def test_never_raises(self):
        # Should never raise regardless of input
        for bad in ["", "   ", "!@#$%", "a", "1234"]:
            try:
                looks_like_address(bad)
            except Exception as e:
                self.fail(f"looks_like_address raised {e!r} for {bad!r}")


class TestRenderAddress(unittest.TestCase):

    def test_29x90_returns_landscape_dimensions(self):
        # Address labels are rendered landscape (90mm wide, 29mm tall) so text
        # reads left-to-right; the rasterizer auto-rotates to portrait for printing.
        img = render_address("jane smith 123 main st springfield il 62701", "29x90")
        w, h = label_dims("29x90")
        self.assertEqual(img.size, (h, w))  # landscape: height becomes width

    def test_62x100_returns_landscape_dimensions(self):
        img = render_address("jane smith 123 main st springfield il 62701", "62x100")
        w, h = label_dims("62x100")
        self.assertEqual(img.size, (h, w))  # landscape: height becomes width

    def test_long_address_is_not_clipped(self):
        img = render_address(
            "bartholomew featherstonehaugh 12345 southwest martin luther king "
            "junior boulevard apartment 1204 san bernardino california 92401"
        )
        _, top, _, bottom = ImageOps.invert(img.convert("L")).getbbox()
        self.assertGreater(top, 0)
        self.assertLess(bottom, img.height)

    def test_font_size_is_kept_when_the_address_fits(self):
        raw = "jane smith 123 main st springfield il 62701"
        w, h = label_dims("29x90")
        expected = render_text(format_address(raw), label_width_px=h,
                               label_height_px=w, font_size=60)
        self.assertEqual(render_address(raw, font_size=60).tobytes(), expected.tobytes())

    def test_default_label_is_29x90(self):
        img = render_address("jane smith 123 main st springfield il 62701")
        w, h = label_dims("29x90")
        self.assertEqual(img.size, (h, w))


class TestPrintHint(unittest.TestCase):

    def test_hint_printed_to_stderr_for_address_input(self):
        from ohbrother.cli import _cmd_print
        import argparse

        args = argparse.Namespace(
            text="123 main st springfield il 62701",
            image=None,
            printer=None,
            model="QL-800",
            label="62",
            rotate="auto",
            dpi_600=False,
            hq=True,
            cut=True,
            dither=False,
            threshold=70.0,
            red=False,
            font_size=90,
            font=None,
            padding=10,
            text_color="black",
            dry_run=True,
        )

        stderr_capture = StringIO()
        with patch("sys.stderr", stderr_capture):
            _cmd_print(args)

        self.assertIn("ohbrother address", stderr_capture.getvalue())

    def test_no_hint_for_plain_text(self):
        from ohbrother.cli import _cmd_print
        import argparse

        args = argparse.Namespace(
            text="Hello World",
            image=None,
            printer=None,
            model="QL-800",
            label="62",
            rotate="auto",
            dpi_600=False,
            hq=True,
            cut=True,
            dither=False,
            threshold=70.0,
            red=False,
            font_size=90,
            font=None,
            padding=10,
            text_color="black",
            dry_run=True,
        )

        stderr_capture = StringIO()
        with patch("sys.stderr", stderr_capture):
            _cmd_print(args)

        self.assertNotIn("ohbrother address", stderr_capture.getvalue())


class TestDryRun(unittest.TestCase):

    def test_dry_run_never_looks_for_a_printer(self):
        from ohbrother import cli

        address = "jane smith 123 main st springfield il 62701"
        for argv in (["print", "hi"], ["address", address]):
            with self.subTest(argv[0]), \
                    patch("sys.argv", ["ohbrother", *argv, "--dry-run"]), \
                    patch("ohbrother.detect.discover",
                          side_effect=AssertionError("looked for a printer")), \
                    patch("sys.stdout", StringIO()) as out:
                cli.main()
                self.assertIn("[dry-run]", out.getvalue())


if __name__ == "__main__":
    unittest.main()
