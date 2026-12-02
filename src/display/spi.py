"""SPI3, shared by the screen, the SD card and the touch controller."""

import ctypes
import fcntl

SPI_IOC_MESSAGE_1 = 0x40206B00


class _Transfer(ctypes.Structure):  # struct spi_ioc_transfer from linux/spi/spidev.h
    _fields_ = [("tx_buf", ctypes.c_uint64), ("rx_buf", ctypes.c_uint64),
                ("len", ctypes.c_uint32), ("speed_hz", ctypes.c_uint32),
                ("delay_usecs", ctypes.c_uint16), ("bits_per_word", ctypes.c_uint8),
                ("cs_change", ctypes.c_uint8), ("tx_nbits", ctypes.c_uint8),
                ("rx_nbits", ctypes.c_uint8), ("word_delay_usecs", ctypes.c_uint8),
                ("pad", ctypes.c_uint8)]


def open_spi(device: str, hz: int):
    """Open a spidev device in SPI mode 0 (periphery SPI)."""
    from periphery import SPI  # imported here so the dummy mode works without it

    try:
        return SPI(device, 0, hz)
    except OSError as exc:
        raise OSError(exc.errno, f"{device}: {exc.strerror or exc}") from exc


def transfer(spi, data: bytes, hz: int) -> bytes:
    """Send `data` at `hz` and return what came back at the same time.

    The clock is given with each transfer, so devices with different speeds can share
    one spidev device (the SD card at 20 MHz, the touch controller at 1 MHz).
    """
    buf = bytearray(data)
    c_buf = (ctypes.c_ubyte * len(buf)).from_buffer(buf)
    xfer = _Transfer(tx_buf=ctypes.addressof(c_buf), rx_buf=ctypes.addressof(c_buf),
                     len=len(buf), speed_hz=hz, bits_per_word=8)
    fcntl.ioctl(spi.fd, SPI_IOC_MESSAGE_1, xfer)
    del c_buf  # lets go of buf, so bytes() may copy it
    return bytes(buf)
