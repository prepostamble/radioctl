"""Fault injection at the descriptor / compiled encoder boundary."""
import unittest
from dataclasses import replace
from unittest.mock import patch

import descriptor
from core.generate import emit
from radioctl.abi import Op
from radioctl.capabilities import Field, make_descriptor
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

    def test_unrepresentable_rx_arguments(self):
        data = make_descriptor("Too small", 1, 0, {2: ()},
                               {Op.STATUS: (), Op.CANCEL: (), Op.RX: (Field(1, (1, 2)),)},
                               minor=2, max_request=2)
        with self.assertRaisesRegex(ValueError, "arguments exceed"):
            emit(None, data, "No fit", (1, 0), minor=2)

    def test_unimplemented_metadata_refused(self):
        with patch.object(descriptor, "CONTROLLER_METADATA", descriptor.CONTROLLER_METADATA[:-1]):
            with self.assertRaisesRegex(ValueError, "encoding"):
                list(sx_constraints(descriptor.descriptor()))
