"""USB (PyUSB) and Mock transports for Silhouette Cameo 5 Alpha."""

from __future__ import annotations

import errno
import logging
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass

from .protocol import (
    CAMEO_5_ALPHA,
    CMD_ENQ,
    CMD_EOT,
    CMD_ESC,
    CMD_ETX,
    CMD_NAK,
    HARDWARE_SPECS,
    QUERY_CARRIAGE_CALIBRATION,
    QUERY_FIRMWARE_VERSION,
    QUERY_OPTICS_CALIBRATION,
    VENDOR_ID_GRAPHTEC,
    VENDOR_ID_SILHOUETTE_5A,
    HardwareSpec,
)

logger = logging.getLogger(__name__)


class TransportError(RuntimeError):
    """Base error for cutter transport failures."""


class DeviceNotFoundError(TransportError):
    """Raised when no supported Silhouette device is connected."""


class USBPermissionError(TransportError):
    """Raised when the process lacks permissions to open the USB device."""


@dataclass
class DeviceIdentity:
    hardware: HardwareSpec
    vendor_id: int
    product_id: int
    serial_number: str | None = None
    location: str = "unknown"


class Transport(ABC):
    """Low-level byte transport to a Silhouette cutter."""

    backend_name: str = "unknown"

    @abstractmethod
    def connect(self) -> DeviceIdentity:
        """Open connection if not already open and return DeviceIdentity."""

    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if transport currently holds an open device handle."""

    @abstractmethod
    def write_bytes(self, data: bytes, timeout_ms: int = 10000) -> int:
        """Write raw bytes to endpoint OUT."""

    @abstractmethod
    def read_bytes(self, size: int = 64, timeout_ms: int = 5000) -> bytes:
        """Read up to size bytes from endpoint IN."""

    @abstractmethod
    def close(self) -> None:
        """Release any open transport resources."""


class PyUSBTransport(Transport):
    """Linux/macOS USB bulk transport via PyUSB (libusb-1.0)."""

    backend_name = "usb"
    ENDPOINT_OUT = 0x01
    ENDPOINT_IN = 0x82

    def __init__(self) -> None:
        self._dev = None
        self._identity: DeviceIdentity | None = None

    def is_connected(self) -> bool:
        return self._dev is not None and self._identity is not None

    def connect(self) -> DeviceIdentity:
        if self._dev is not None and self._identity is not None:
            return self._identity

        import usb.core
        import usb.util

        dev = None
        matched_spec: HardwareSpec | None = None

        for spec in HARDWARE_SPECS:
            dev = usb.core.find(idVendor=spec.vendor_id, idProduct=spec.product_id)
            if dev is not None:
                matched_spec = spec
                break

        # Fallback: probe any device with Cameo 5A or Graphtec VID
        if dev is None:
            for vid in (VENDOR_ID_SILHOUETTE_5A, VENDOR_ID_GRAPHTEC):
                dev = usb.core.find(idVendor=vid)
                if dev is not None:
                    matched_spec = HardwareSpec(
                        vendor_id=dev.idVendor,
                        product_id=dev.idProduct,
                        name=f"Silhouette_Unknown_{dev.idVendor:04x}_{dev.idProduct:04x}",
                        width_mm=330.2,
                        length_mm=3000.0,
                        max_pressure=40 if vid == VENDOR_ID_SILHOUETTE_5A else 33,
                        quad_regmarks=(vid == VENDOR_ID_SILHOUETTE_5A),
                    )
                    break

        if dev is None or matched_spec is None:
            raise DeviceNotFoundError(
                "No Silhouette cutter found on USB (checked VID 0x3844 and 0x0b4d)."
            )

        try:
            if dev.is_kernel_driver_active(0):
                logger.info("Detaching active kernel driver on interface 0")
                dev.detach_kernel_driver(0)
        except NotImplementedError:
            pass
        except usb.core.USBError as exc:
            if exc.errno == errno.EACCES:
                raise USBPermissionError(
                    f"Permission denied opening USB device {dev.idVendor:04x}:{dev.idProduct:04x}. "
                    "Install deploy/99-silhouette.rules into /etc/udev/rules.d/ and reload udev."
                ) from exc
            raise TransportError(f"Failed checking/detaching kernel driver: {exc}") from exc

        try:
            dev.set_configuration()
        except usb.core.USBError as exc:
            if exc.errno == errno.EACCES:
                raise USBPermissionError(
                    f"Permission denied configuring USB device {dev.idVendor:04x}:{dev.idProduct:04x}."
                ) from exc
            # Often benign if already configured
            logger.debug("set_configuration returned non-fatal USBError: %s", exc)

        try:
            usb.util.claim_interface(dev, 0)
        except usb.core.USBError as exc:
            if exc.errno == errno.EACCES:
                raise USBPermissionError(
                    f"Permission denied claiming USB interface 0 on {dev.idVendor:04x}:{dev.idProduct:04x}."
                ) from exc
            raise TransportError(f"Failed to claim USB interface 0: {exc}") from exc

        serial: str | None = None
        try:
            serial = usb.util.get_string(dev, dev.iSerialNumber) if dev.iSerialNumber else None
        except Exception:
            serial = None

        bus = getattr(dev, "bus", -1)
        addr = getattr(dev, "address", -1)
        self._dev = dev
        self._identity = DeviceIdentity(
            hardware=matched_spec,
            vendor_id=dev.idVendor,
            product_id=dev.idProduct,
            serial_number=serial,
            location=f"usb bus={bus} addr={addr}",
        )
        return self._identity

    def write_bytes(self, data: bytes, timeout_ms: int = 10000) -> int:
        if self._dev is None:
            self.connect()
        try:
            return int(self._dev.write(self.ENDPOINT_OUT, data, timeout=timeout_ms))
        except Exception as exc:
            self.close()
            raise TransportError(f"USB write failed ({len(data)} bytes): {exc}") from exc

    def read_bytes(self, size: int = 64, timeout_ms: int = 5000) -> bytes:
        if self._dev is None:
            self.connect()
        try:
            raw = self._dev.read(self.ENDPOINT_IN, size, timeout=timeout_ms)
            return bytes(raw)
        except Exception as exc:
            # Timeouts are common when draining unread buffers; don't drop handle on ETIMEDOUT
            if getattr(exc, "errno", None) == errno.ETIMEDOUT:
                raise TimeoutError(f"USB read timed out after {timeout_ms}ms") from exc
            self.close()
            raise TransportError(f"USB read failed: {exc}") from exc

    def close(self) -> None:
        if self._dev is not None:
            try:
                import usb.util

                usb.util.release_interface(self._dev, 0)
                usb.util.dispose_resources(self._dev)
            except Exception:
                pass
        self._dev = None
        self._identity = None


class MockTransport(Transport):
    """In-memory Cameo 5 Alpha simulator for offline testing and dry runs."""

    backend_name = "mock"

    def __init__(
        self,
        firmware: str = "CAMEO 5 ALPHA V1.02",
        tool_setup: str = "2,0",
        status_code: bytes = b"0",
        serial_number: str = "MOCK5A001",
    ) -> None:
        self.firmware = firmware
        self.tool_setup = tool_setup
        self.status_code = status_code
        self.serial_number = serial_number
        self._connected = False
        self._rx_queue: deque[bytes] = deque()
        self.tx_log: list[bytes] = []

    def is_connected(self) -> bool:
        return self._connected

    def connect(self) -> DeviceIdentity:
        self._connected = True
        return DeviceIdentity(
            hardware=CAMEO_5_ALPHA,
            vendor_id=CAMEO_5_ALPHA.vendor_id,
            product_id=CAMEO_5_ALPHA.product_id,
            serial_number=self.serial_number,
            location="mock://cameo5alpha",
        )

    def write_bytes(self, data: bytes, timeout_ms: int = 10000) -> int:
        if not self._connected:
            self.connect()
        self.tx_log.append(data)

        if data == CMD_ESC + CMD_ENQ:
            self._rx_queue.append(self.status_code + CMD_ETX)
        elif data == CMD_ESC + CMD_NAK:
            self._rx_queue.append(self.tool_setup.encode("ascii") + CMD_ETX)
        elif data == CMD_ESC + CMD_EOT:
            pass
        elif data == QUERY_FIRMWARE_VERSION + CMD_ETX:
            self._rx_queue.append(self.firmware.encode("ascii") + CMD_ETX)
        elif data in (
            QUERY_OPTICS_CALIBRATION + CMD_ETX,
            QUERY_CARRIAGE_CALIBRATION + CMD_ETX,
        ):
            self._rx_queue.append(b"    0,    0" + CMD_ETX)
        elif data.startswith((b"TB123,", b"TB124,", b"TB23,")):
            self._rx_queue.append(b"    0" + CMD_ETX)
        return len(data)

    def read_bytes(self, size: int = 64, timeout_ms: int = 5000) -> bytes:
        if not self._rx_queue:
            raise TimeoutError("MockTransport RX buffer empty")
        return self._rx_queue.popleft()

    def close(self) -> None:
        self._connected = False
        self._rx_queue.clear()

    def transcript(self) -> bytes:
        """Return concatenated bytes written so far."""
        return b"".join(self.tx_log)

    def clear_log(self) -> None:
        self.tx_log.clear()
