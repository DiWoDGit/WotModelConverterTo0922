import sys
from modules import collision_builder as _implementation
sys.modules[__name__] = _implementation
