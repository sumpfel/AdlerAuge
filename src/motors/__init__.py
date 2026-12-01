"""The camera's motors: the stepper turns it (pan), the servo tilts it.

Both get their outputs from the pins package (or DummyPin), so they also run without hardware.
"""

from .servo import Servo
from .stepper import Stepper

__all__ = ["Servo", "Stepper"]
