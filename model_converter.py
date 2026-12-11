import sys
from modules import model_converter as _implementation
sys.modules[__name__] = _implementation
