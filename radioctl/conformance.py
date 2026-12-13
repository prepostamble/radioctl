"""Non-transmitting conformance checks for third-party device transports."""

from contextlib import suppress
import time

from .abi import Op, ProtocolError, State
from .capabilities import ConfigurationError
from .configuration import resolve_configuration, resolve_fields
from .session import Rejected, Session


def check(transport, *, exercise_rx=False, profile=None, radio_index=0):
    """Check discovery and status through a framed transport or an existing Session."""
    session = transport if isinstance(transport, Session) else Session(transport)
    radios = session.negotiate()
    if not 0 <= radio_index < len(radios):
        raise ConfigurationError("invalid_radio", "Selected radio index is outside the enumerated set")
    results = []
    for radio in radios:
        status = radio.status()
        if not status.unavailable_operations <= radio.capabilities.operations.keys():
            raise ProtocolError("Runtime state references an unknown operation")
        result = {"index": radio.index, "name": radio.capabilities.name,
                  "state": status.state.name, "families": list(radio.capabilities.families),
                  "operations": list(radio.capabilities.operations)}
        if radio.capabilities.supports_readback():
            result["committed_readable"] = radio.read_configuration() is not None
        if radio.capabilities.supports_readback(effective=True):
            result["effective_readable"] = radio.read_configuration(effective=True) is not None
        results.append(result)
    if exercise_rx:
        radio = radios[radio_index]
        radio.capabilities.require_operation(Op.RX)
        if not radio.capabilities.supports_readback(effective=True):
            raise ConfigurationError("readback_unsupported", "RX exercise needs configuration readback")
        previous = radio.read_configuration()
        if profile is None:
            config = resolve_configuration(radio.capabilities, {}, base=previous.configuration if previous else None)
            rx_arguments = None
        else:
            from .profiles import validate_profile
            validated = validate_profile(profile, radio, status=radio.status())
            config, rx_arguments = validated.configuration, validated.operations.get(Op.RX)
        if rx_arguments is None:
            rx_arguments = resolve_fields(radio.capabilities.operations[Op.RX], {}, 1, Op.RX)
        verified = radio.apply_configuration(config, rx_arguments=rx_arguments)
        result = results[radio_index]
        result["verified_configuration"] = verified.identifier
        token = radio.operate(Op.RX, rx_arguments)
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                state = radio.status().state
                if state == State.RX:
                    break
                if state in (State.IDLE, State.DISABLED, State.FAULT):
                    raise ProtocolError(f"RX terminated during exercise ({state.name})")
                time.sleep(0.025)
            else:
                raise TimeoutError("Timed out waiting for RX readiness")
            if radio.read_configuration(effective=True) != verified:
                raise ProtocolError("RX activated a different configuration")
        finally:
            if not session.failed:
                with suppress(Rejected):
                    radio.cancel(token)
                session.wait_completion(radio.index, token)
        if previous is not None and previous.configuration != verified.configuration:
            radio.apply_configuration(previous.configuration)
            result["restored_prior_values"] = True
        result["final_state"] = radio.status().state.name
        if result["final_state"] != State.IDLE.name:
            raise ProtocolError("Device failed to return to idle after the configuration exercise")
    return {"identity": session.identity, "wire_abi": session.version, "firmware": session.firmware_version,
            "radios": results, "rx_exercise": exercise_rx}
