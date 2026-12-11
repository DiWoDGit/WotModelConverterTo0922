import sys
from modules import xml_converter as _implementation
sys.modules[__name__] = _implementation
