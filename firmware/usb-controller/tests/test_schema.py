"""Fault injection at the descriptor / compiled encoder boundary."""
import unittest
from dataclasses import replace
from unittest.mock import patch

import descriptor
from generate_descriptor import sx_constraints


class Specialization(unittest.TestCase):
    def test_unimplemented_constraints_refused(self):
        for index, change in [(1, dict(values=(125000, 500000))), (2, dict(step=2)),
                              (3, dict(unit=1)), (5, dict(values=(1, 65536)))]:
            fields = list(descriptor.PHY)
            fields[index] = replace(fields[index], **change)
            with self.subTest(index=index), patch.object(descriptor, "PHY", tuple(fields)):
                with self.assertRaises(ValueError):
                    list(sx_constraints(descriptor.descriptor()))

    def test_unimplemented_metadata_refused(self):
        with patch.object(descriptor, "CONTROLLER_METADATA", descriptor.CONTROLLER_METADATA[:-1]):
            with self.assertRaisesRegex(ValueError, "encoding"):
                list(sx_constraints(descriptor.descriptor()))
