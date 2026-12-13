import argparse
from pathlib import Path
from types import SimpleNamespace
import unittest

from radioctl import Op, Session
from radioctl.apps.cli import selected, visits
from radioctl.sim.virtual import virtual_link


class StandaloneTest(unittest.TestCase):
    def test_scan_uses_advertised_configuration_and_acquisition_defaults(self):
        radio, = Session(virtual_link("lora-scan")).negotiate()
        visit, = visits(SimpleNamespace(profile=None, schedule=None, order=None), radio)
        self.assertEqual(visit.configuration.fields[2], 125000)
        radio.capabilities.encode_arguments(Op.ACQUIRE, visit.arguments)

    def test_schedule_order_and_single_receive_profile(self):
        radio, = Session(virtual_link("lora-scan")).negotiate()
        schedule = Path("examples/lora-schedule.json")
        plan = visits(SimpleNamespace(profile=None, schedule=schedule, order="narrow,wide,narrow"), radio)
        self.assertEqual([visit.name for visit in plan], ["narrow", "wide", "narrow"])
        args = argparse.Namespace(tx_phy=False, config=None, profile=Path("examples/lora-rx.json"))
        self.assertEqual(selected(args, radio).fields[2], 62500)

    def test_fixed_transmit_configuration_comes_from_the_device(self):
        radio, = Session(virtual_link("restricted")).negotiate()
        args = argparse.Namespace(tx_phy=False, config=None, profile=None)
        self.assertEqual(selected(args, radio, transmit=True), radio.capabilities.tx_fixed)
