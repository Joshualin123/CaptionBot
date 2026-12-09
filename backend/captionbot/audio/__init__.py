"""Audio capture and speech segmentation."""

from .capture import AudioCapture
from .devices import AudioDeviceError, list_devices, resolve_loopback
from .segmenter import Segment, Segmenter

__all__ = ["AudioCapture", "AudioDeviceError", "Segment", "Segmenter", "list_devices", "resolve_loopback"]
