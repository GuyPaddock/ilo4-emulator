"""Exercise the file-scope audit on synthetic bytes without a firmware image."""

import unittest

from firmware_integrity import check_spans, compare, digest


class FileScopeTests(unittest.TestCase):
    """Check approval boundaries against complete candidate files."""

    original = b"0123456789"
    candidate = b"01AB45C789"
    code = (1, 8)
    spans = ((2, 4, digest(b"AB")), (6, 7, digest(b"C")))

    def test_expected_postimage(self) -> None:
        """Accept exactly the approved replacement bytes in two disjoint spans."""
        check_spans(self.original, self.candidate, self.code, self.spans)

    def test_extra_byte_changes(self) -> None:
        """Reject an extra change before, between, inside or after approved spans."""
        for position in range(len(self.candidate)):
            with self.subTest(position=position):
                altered = bytearray(self.candidate)
                altered[position] ^= 1
                with self.assertRaises(ValueError):
                    check_spans(self.original, bytes(altered), self.code, self.spans)

    def test_size_change(self) -> None:
        """Reject appended or removed bytes even when approved changes match."""
        for altered in (self.candidate + b"0", self.candidate[:-1]):
            with self.subTest(length=len(altered)), self.assertRaises(ValueError):
                check_spans(self.original, altered, self.code, self.spans)

    def test_invalid_policy(self) -> None:
        """Reject overlapping spans and approval extending beyond the code area."""
        for bounds in (((2, 5), (4, 7)), ((0, 1),), ((7, 9),), ((4, 4),)):
            spans = tuple((a, b, digest(self.original[a:b])) for a, b in bounds)
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                check_spans(self.original, self.original, self.code, spans)

    def test_empty_approval(self) -> None:
        """An empty approval accepts only the unchanged reference."""
        check_spans(self.original, self.original, self.code, ())
        with self.assertRaises(ValueError):
            check_spans(self.original, self.candidate, self.code, ())

    def test_unknown_reference(self) -> None:
        """A candidate cannot establish trust by supplying itself as the reference."""
        with self.assertRaises(ValueError):
            compare(self.candidate, self.candidate)
