"""Optional application integrations available in this installation."""

from importlib.util import find_spec

SENSORS_INSTALLED = find_spec("sensors") is not None
