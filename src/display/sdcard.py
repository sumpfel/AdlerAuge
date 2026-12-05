"""The SD card slot on the TFT module, on the same SPI wires as the display.

Reads and writes the raw card in blocks of 512 bytes, like a disk without a file
system. Works with SDHC/SDXC cards and old SD cards up to 2 GB, not with MMC cards.

The card's chip select (SD_CS) is a normal GPIO pin, not the SPI chip select: the card
must stay selected for a whole command with its answer and data, and spidev drops the
chip select after every transfer. Meanwhile the bus lock keeps the display and the
touch controller off the wires. /dev/spidev3.1 is only used for the clock, and its chip
select pin 26 stays free.

    card = SDCard()
    print(card.size_bytes)
    first = card.read(0)          # block 0
    card.write(100, bytes(512))   # overwrites block 100: careful with formatted cards

Wiring: doc/wiring.md
"""

import contextlib
import time

from pins import GpioPin

from .sharing import BusLock
from .spi import open_spi, transfer

SPI_DEVICE = "/dev/spidev3.1"
BLOCK_SIZE = 512
START_HZ = 400_000  # cards must be started at 100-400 kHz

# SPI-mode commands
GO_IDLE, SEND_IF_COND, SEND_CSD, STOP_TRANSMISSION, SET_BLOCKLEN = 0, 8, 9, 12, 16
READ_SINGLE, READ_MULTIPLE, WRITE_SINGLE, WRITE_MULTIPLE = 17, 18, 24, 25
SD_SEND_OP_COND, APP_CMD, READ_OCR = 41, 55, 58
START_TOKEN, MULTI_WRITE_TOKEN, STOP_TOKEN = 0xFE, 0xFC, 0xFD
IDLE = 0x01  # R1 answer: still starting up


class SDCardError(Exception):
    """The card did not answer, or answered with an error."""


class SDCard:
    """An SD card on SPI3. Opening it starts the card up."""

    def __init__(self, cs_pin: int | str = 16, *, spi_hz: int = 20_000_000,
                 spi_device: str = SPI_DEVICE):
        stack = contextlib.ExitStack()
        try:
            self._cs = GpioPin(cs_pin, idle_high=True)
            stack.callback(self._cs.close)
            self._bus = BusLock()
            stack.callback(self._bus.close)
            self._spi = open_spi(spi_device, START_HZ)
            stack.callback(self._spi.close)
            self._hz = START_HZ
            self._start()
            self._hz = spi_hz
        except BaseException:
            stack.close()
            raise
        self._stack = stack

    @property
    def size_bytes(self) -> int:
        return self.block_count * BLOCK_SIZE

    def read(self, block: int, count: int = 1) -> bytes:
        """Read `count` blocks starting at block number `block`."""
        self._check_range(block, count)
        with self._selected():
            if count == 1:
                self._expect_ok(self._command(READ_SINGLE, self._address(block)), "read")
                return self._read_data(BLOCK_SIZE)
            self._expect_ok(self._command(READ_MULTIPLE, self._address(block)), "read")
            blocks = [self._read_data(BLOCK_SIZE) for _ in range(count)]
            self._command(STOP_TRANSMISSION, 0, wait=False)
            self._wait_ready()
        return b"".join(blocks)

    def write(self, block: int, data: bytes) -> None:
        """Write `data` (a multiple of 512 bytes) starting at block number `block`."""
        if not data or len(data) % BLOCK_SIZE:
            raise ValueError(f"data must be a multiple of {BLOCK_SIZE} bytes")
        count = len(data) // BLOCK_SIZE
        self._check_range(block, count)
        with self._selected():
            if count == 1:
                self._expect_ok(self._command(WRITE_SINGLE, self._address(block)), "write")
                self._write_data(START_TOKEN, data)
            else:
                self._expect_ok(self._command(WRITE_MULTIPLE, self._address(block)), "write")
                for start in range(0, len(data), BLOCK_SIZE):
                    self._write_data(MULTI_WRITE_TOKEN, data[start:start + BLOCK_SIZE])
                self._wait_ready()
                self._transfer(bytes([STOP_TOKEN, 0xFF]))
            self._wait_ready()  # the card is busy until the data is stored

    def close(self) -> None:
        self._stack.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------------ starting up

    def _start(self) -> None:
        # >= 74 clocks with the card not selected switch it on.
        with self._bus:
            self._transfer(b"\xff" * 10)
        for _ in range(5):
            with self._selected():
                try:
                    answer = self._command(GO_IDLE, 0, crc=0x95, wait=False)
                except SDCardError:
                    answer = None
            if answer == IDLE:
                break
        else:
            raise SDCardError("no card, or it does not answer (check SD_CS and MISO)")

        with self._selected():
            answer = self._command(SEND_IF_COND, 0x1AA, crc=0x87)
            echo = self._transfer(b"\xff" * 4)
        version2 = not answer & 0x04  # old cards do not know this command
        if version2 and (echo[2] & 0x0F != 0x01 or echo[3] != 0xAA):
            raise SDCardError("the card does not take 3.3 V")

        deadline = time.monotonic() + 1.0
        while True:
            with self._selected():
                self._command(APP_CMD, 0)
                answer = self._command(SD_SEND_OP_COND, 0x40000000 if version2 else 0)
            if answer == 0:
                break
            if answer != IDLE:
                raise SDCardError(f"not an SD card (answer {answer:#04x})")
            if time.monotonic() > deadline:
                raise SDCardError("the card does not finish starting up")
            time.sleep(0.01)

        self.high_capacity = False  # SDHC/SDXC count in blocks, older cards in bytes
        if version2:
            with self._selected():
                self._expect_ok(self._command(READ_OCR, 0), "read OCR")
                self.high_capacity = bool(self._transfer(b"\xff" * 4)[0] & 0x40)
        if not self.high_capacity:
            with self._selected():
                self._expect_ok(self._command(SET_BLOCKLEN, BLOCK_SIZE), "set block size")
        with self._selected():
            self._expect_ok(self._command(SEND_CSD, 0), "read CSD")
            self.block_count = blocks_from_csd(self._read_data(16))

    # ------------------------------------------------------------------ protocol

    @contextlib.contextmanager
    def _selected(self):
        """Select the card for one command with its answer and data."""
        with self._bus:
            self._cs.write(False)
            try:
                yield
            finally:
                self._cs.write(True)
                self._transfer(b"\xff")  # one more byte, so the card lets go of MISO

    def _transfer(self, data: bytes) -> bytes:
        return transfer(self._spi, data, self._hz)

    def _command(self, index: int, argument: int, crc: int = 0x01, wait: bool = True) -> int:
        """Send a command and return its R1 answer (0 = ok). The CRC only counts for
        the first two commands, after that the card ignores it."""
        if wait:
            self._wait_ready()
        self._transfer(bytes([0x40 | index]) + argument.to_bytes(4, "big") + bytes([crc]))
        if index == STOP_TRANSMISSION:
            self._transfer(b"\xff")  # skip the byte that was still coming in
        for _ in range(10):
            answer = self._transfer(b"\xff")[0]
            if not answer & 0x80:
                return answer
        raise SDCardError(f"no answer to command {index}")

    def _wait_ready(self, timeout_s: float = 0.5) -> None:
        """While busy the card holds MISO low."""
        deadline = time.monotonic() + timeout_s
        while self._transfer(b"\xff")[0] != 0xFF:
            if time.monotonic() > deadline:
                raise SDCardError("the card stays busy")

    def _read_data(self, size: int) -> bytes:
        deadline = time.monotonic() + 0.3
        while (token := self._transfer(b"\xff")[0]) == 0xFF:
            if time.monotonic() > deadline:
                raise SDCardError("read timed out")
        if token != START_TOKEN:
            raise SDCardError(f"read failed (error token {token:#04x})")
        return self._transfer(b"\xff" * (size + 2))[:size]  # + 2 bytes CRC, not checked

    def _write_data(self, token: int, block: bytes) -> None:
        self._wait_ready()
        self._transfer(bytes([token]) + block + b"\xff\xff")  # + dummy CRC
        answer = self._transfer(b"\xff")[0] & 0x1F
        if answer != 0x05:
            raise SDCardError(f"the card rejected the data (answer {answer:#04x})")

    def _address(self, block: int) -> int:
        return block if self.high_capacity else block * BLOCK_SIZE

    def _check_range(self, block: int, count: int) -> None:
        if count < 1 or block < 0 or block + count > self.block_count:
            raise ValueError(f"blocks {block}..{block + count - 1} are outside the card"
                             f" (0..{self.block_count - 1})")

    @staticmethod
    def _expect_ok(answer: int, what: str) -> None:
        if answer != 0:
            raise SDCardError(f"{what} failed (answer {answer:#04x})")


def blocks_from_csd(csd: bytes) -> int:
    """Card size in 512-byte blocks, from the 16-byte CSD register."""
    if csd[0] >> 6 == 1:  # CSD version 2: SDHC/SDXC
        c_size = (csd[7] & 0x3F) << 16 | csd[8] << 8 | csd[9]
        return (c_size + 1) * 1024
    read_bl_len = csd[5] & 0x0F
    c_size = (csd[6] & 0x03) << 10 | csd[7] << 2 | csd[8] >> 6
    c_size_mult = (csd[9] & 0x03) << 1 | csd[10] >> 7
    return (c_size + 1) << (c_size_mult + 2 + read_bl_len - 9)
