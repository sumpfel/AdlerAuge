"""Weather sensors of the camera: temperature and humidity from a DHT11."""

from .dht11 import DHT11, DummyDHT11, Reading, SensorError

__all__ = ["DHT11", "DummyDHT11", "Reading", "SensorError"]
