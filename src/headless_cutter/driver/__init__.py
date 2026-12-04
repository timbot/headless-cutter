"""Cameo 5 Alpha GPGL protocol, USB/Mock transports, and high-level controller."""

from .controller import CameoController
from .protocol import CAMEO_5_ALPHA, HARDWARE_SPECS, HardwareSpec
from .transport import MockTransport, PyUSBTransport, Transport, USBPermissionError

__all__ = [
    "CAMEO_5_ALPHA",
    "CameoController",
    "HARDWARE_SPECS",
    "HardwareSpec",
    "MockTransport",
    "PyUSBTransport",
    "Transport",
    "USBPermissionError",
]
