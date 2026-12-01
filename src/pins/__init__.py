"""The pins of the Orange Pi Zero 3W header: GPIO and hardware PWM.

This is the only package that talks to the hardware directly. The motors and the
sensor get their pins from here. On the Orange Pi this needs root.
"""

from .dummy import DummyPin
from .gpio import GpioPin, gpio_line
from .pwm import PwmOutput

__all__ = ["DummyPin", "GpioPin", "PwmOutput", "gpio_line"]
