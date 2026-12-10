# -*- coding: utf-8 -*-
"""WoT 0.9.22 contour PNG fallback hook (Python 2.7)."""
from __future__ import print_function


_CONTOUR_RESOURCE_ROOT = 'gui/maps/icons/vehicle/contour/'
_CONTOUR_SCALEFORM_ROOT = '../maps/icons/vehicle/contour/'
_UNKNOWN_ICON_PATH = _CONTOUR_SCALEFORM_ROOT + 'unknown.png'
_ICON_PATH_CACHE = {}


def _to_resource_path(scaleform_path):
    if scaleform_path.startswith('../'):
        return 'gui/' + scaleform_path[3:]
    return scaleform_path


def resolve_contour_icon_path(icon_name, original_path, is_file, unknown_path):
    """Return a Scaleform PNG path, checking the exact name before its alias."""
    candidates = []
    seen = set()

    if original_path:
        resource_path = _to_resource_path(original_path)
        if (resource_path.lower().startswith(_CONTOUR_RESOURCE_ROOT) and
                resource_path.lower().endswith('.png')):
            key = resource_path.lower()
            candidates.append((key, resource_path, original_path))
            seen.add(key)

    normalized_name = str(icon_name or '').replace(':', '-').strip()
    names = []
    if normalized_name:
        names.append(normalized_name)
        # Some package builds omit the nation prefix from the contour filename.
        if '-' in normalized_name:
            unprefixed_name = normalized_name.split('-', 1)[1]
            if unprefixed_name and unprefixed_name not in names:
                names.append(unprefixed_name)

    for name in names:
        if name.lower().endswith('.png'):
            name = name[:-4]
        resource_path = _CONTOUR_RESOURCE_ROOT + name + '.png'
        key = resource_path.lower()
        if key in seen:
            continue
        seen.add(key)
        scaleform_path = _CONTOUR_SCALEFORM_ROOT + name + '.png'
        candidates.append((key, resource_path, scaleform_path))

    for _key, resource_path, scaleform_path in candidates:
        try:
            if is_file(resource_path):
                return scaleform_path
        except Exception:
            pass

    return unknown_path or _UNKNOWN_ICON_PATH


def _install_hook():
    try:
        import ResMgr
    except ImportError:
        # Allows the path resolver to be unit-tested outside the game client.
        return

    try:
        from gui.battle_control.arena_info import arena_vos
        from gui.battle_control.arena_info import settings
        vehicle_type_info_class = arena_vos.VehicleTypeInfoVO
        method_name = '_VehicleTypeInfoVO__setVehicleData'
        original_method = getattr(vehicle_type_info_class, method_name)
    except Exception as error:
        print('[ContourPNG] Could not locate VehicleTypeInfoVO hook:', error)
        return

    if getattr(original_method, '_contour_png_fallback_hook', False):
        return

    def _patched_set_vehicle_data(self, vehicle_descr=None):
        original_method(self, vehicle_descr)

        icon_name = getattr(self, 'iconName', None)
        icon_path = getattr(self, 'iconPath', None)
        print(
            '[ContourPNG] VehicleTypeInfoVO called: descr=%r name=%r path=%r'
            % (vehicle_descr is not None, icon_name, icon_path)
        )

        if vehicle_descr is None:
            return
        if not icon_name or icon_name == settings.UNKNOWN_CONTOUR_ICON_NAME:
            print('[ContourPNG] Skipped unknown vehicle icon')
            return

        cache_key = (str(icon_name).lower(), str(icon_path).lower())
        resolved_path = _ICON_PATH_CACHE.get(cache_key)
        if resolved_path is None:
            def _is_file(resource_path):
                try:
                    exists = ResMgr.isFile(resource_path)
                    print(
                        '[ContourPNG] ResMgr.isFile(%s) -> %r'
                        % (resource_path, exists)
                    )
                    return exists
                except Exception as error:
                    print(
                        '[ContourPNG] ResMgr.isFile(%s) raised %r'
                        % (resource_path, error)
                    )
                    return False

            resolved_path = resolve_contour_icon_path(
                icon_name,
                icon_path,
                _is_file,
                settings.UNKNOWN_CONTOUR_ICON_SF_PATH
            )
            _ICON_PATH_CACHE[cache_key] = resolved_path
            print(
                '[ContourPNG] Selected icon: name=%s path=%s'
                % (icon_name, resolved_path)
            )

        self.iconPath = resolved_path
        print('[ContourPNG] Applied iconPath=%s' % self.iconPath)

    _patched_set_vehicle_data._contour_png_fallback_hook = True
    setattr(vehicle_type_info_class, method_name, _patched_set_vehicle_data)
    print(
        '[ContourPNG] Hook patched: %s.%s'
        % (vehicle_type_info_class.__name__, method_name)
    )
    print('[ContourPNG] WoT 0.9.22 contour fallback hook loaded')


# The game's mod loader executes mod_*.pyc files from gui/mods.
_install_hook()
