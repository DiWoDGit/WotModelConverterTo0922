# -*- coding: utf-8 -*-
"""HTML replacement for the national Tech Tree screen in World of Tanks 0.9.22.

The native TechTree data model, vehicle actions and update listeners are kept.
Only the LOBBY_TECHTREE view is replaced; LOBBY_RESEARCH remains the stock view.
"""
import json
import os
import urllib
import urlparse

import GUI
import nations

from gui.Scaleform.daapi.settings.views import VIEW_ALIAS
from gui.Scaleform.daapi.view.lobby.hangar.BrowserView import BrowserView
from gui.Scaleform.daapi.view.lobby.techtree import dumpers
from gui.Scaleform.daapi.view.lobby.techtree.data import NationTreeData
from gui.Scaleform.daapi.view.lobby.techtree.listeners import TTListenerDecorator
from gui.Scaleform.daapi.view.lobby.techtree.settings import SelectedNation
from gui.Scaleform.daapi.view.lobby.techtree.techtree_dp import g_techTreeDP
from gui.Scaleform.framework import ConditionalViewSettings, ScopeTemplates, ViewTypes
from gui.game_control.browser_filters import BrowserFilterResult
from gui.shared import EVENT_BUS_SCOPE, events
from gui.shared.gui_items.items_actions import factory as ItemsActionsFactory
from gui.shared.gui_items.items_actions import factory as _ItemsActionsFactory
from gui.shared.gui_items import GUI_ITEM_TYPE
from gui.shared import event_dispatcher as shared_events
from gui.Scaleform.daapi.view.lobby.vehicle_compare.formatters import getTreeNodeCompareData
from helpers import dependency
from skeletons.gui.game_control import IVehicleComparisonBasket

try:
    basestring
except NameError:
    basestring = str

_QUERY_TAG = 'html_techtree'
_FLAGS = {
    'LOCKED': 1,
    'NEXT_2_UNLOCK': 2,
    'UNLOCKED': 4,
    'ENOUGH_XP': 8,
    'ENOUGH_MONEY': 16,
    'IN_INVENTORY': 32,
    'ELITE': 128,
    'PREMIUM': 256,
    'SELECTED': 512,
    'RESTORE_AVAILABLE': 262144,
    'RENT_AVAILABLE': 524288
}


def _json_safe(value):
    if value is None or isinstance(value, (bool, int, long, float, basestring)):
        return value
    if isinstance(value, dict):
        return dict((_json_safe(key), _json_safe(item)) for key, item in value.iteritems())
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if hasattr(value, '_asdict'):
        return _json_safe(value._asdict())
    try:
        return unicode(value)
    except Exception:
        return None


def _html_page_url():
    mods_dir = os.path.dirname(os.path.abspath(__file__))
    version_dir = os.path.abspath(os.path.join(mods_dir, '..', '..', '..', '..'))
    page_path = os.path.join(version_dir, 'gui', 'flash', 'techtree', 'html', 'index.html')
    page_path = page_path.replace('\\', '/')
    return 'file:///' + urllib.quote(page_path, safe='/:') 


class HTMLTechTreeView(BrowserView):
    """BrowserView shell for the national Tech Tree only."""

    cmpBasket = dependency.descriptor(IVehicleComparisonBasket)

    def __init__(self, ctx=None):
        ctx = dict(ctx or {})
        self._data = NationTreeData(dumpers.NationObjDumper())
        self._listener = TTListenerDecorator()
        self._currentNation = None
        self._filterHandler = self.__filter_navigation
        self._canBeClosed = True
        self._override = ''
        self._resolve_load_ctx(ctx)
        ctx['url'] = _html_page_url()
        ctx.setdefault('returnAlias', VIEW_ALIAS.LOBBY_HANGAR)
        super(HTMLTechTreeView, self).__init__(ctx)

    def _resolve_load_ctx(self, ctx):
        nation = ctx.get('nation')
        if nation in nations.INDICES:
            SelectedNation.select(nations.INDICES[nation])
        else:
            SelectedNation.byDefault()
        try:
            self._currentNation = SelectedNation.getName()
        except Exception:
            self._currentNation = None

    def _get_override(self):
        try:
            _, height = GUI.screenResolution()
        except Exception:
            height = 768
        override = ''
        try:
            ticker = self.app.varsManager.isShowTicker()
        except Exception:
            ticker = False
        if height < 768 or (ticker and height == 768):
            override = 'height_less_768'
        self._override = override
        return override

    def _get_nations(self):
        available = g_techTreeDP.getAvailableNations()
        selected = self._currentNation
        if selected not in available:
            try:
                selected = SelectedNation.getName()
            except Exception:
                selected = available[0] if available else None
        return {
            'nations': [{'id': name, 'label': name.upper()} for name in available],
            'selected': selected
        }

    def _load_tree(self, nation):
        available = g_techTreeDP.getAvailableNations()
        if nation not in available or nation not in nations.INDICES:
            raise ValueError('Nation is not available in this client: %s' % nation)
        self._currentNation = nation
        SelectedNation.select(nations.INDICES[nation])
        self._data.load(nations.INDICES[nation], override=self._get_override())
        return {
            'nation': nation,
            'tree': _json_safe(self._data.dump())
        }

    def _send(self, message):
        encoded = json.dumps(_json_safe(message), ensure_ascii=True)
        browser = getattr(self, '_BrowserView__browser', None)
        if browser is None:
            return
        try:
            browser.sendMessage(encoded)
        except Exception:
            pass
        try:
            browser.executeJavascript(
                'if (window.__wotTreeReceive) { window.__wotTreeReceive(%s); }' % encoded,
                None
            )
        except Exception:
            try:
                browser.executeJavascript(
                    'if (window.__wotTreeReceive) { window.__wotTreeReceive(%s); }' % encoded,
                    ''
                )
            except Exception:
                pass

    def _refresh_tree(self):
        if not self._currentNation:
            return
        try:
            result = self._load_tree(self._currentNation)
            self._send({'type': 'push', 'event': 'tree', 'data': result})
        except Exception:
            from debug_utils import LOG_CURRENT_EXCEPTION
            LOG_CURRENT_EXCEPTION()

    def __filter_navigation(self, url, tags):
        if _QUERY_TAG not in tags:
            return BrowserFilterResult()
        parsed = urlparse.urlparse(url)
        params = urlparse.parse_qs(parsed.query)
        action = params.get('action', [''])[0]
        request_id = params.get('id', [''])[0]
        raw_payload = params.get('payload', ['{}'])[0]
        try:
            payload = json.loads(raw_payload) if raw_payload else {}
        except Exception:
            payload = {}
        try:
            data = self.__dispatch(action, payload)
            self._send({
                'type': 'response',
                'id': request_id,
                'action': action,
                'ok': True,
                'data': data
            })
        except Exception as error:
            from debug_utils import LOG_CURRENT_EXCEPTION
            LOG_CURRENT_EXCEPTION()
            self._send({
                'type': 'response',
                'id': request_id,
                'action': action,
                'ok': False,
                'error': unicode(error)
            })
        return BrowserFilterResult(stopNavigation=True)

    def __dispatch(self, action, payload):
        if action == 'get_nations':
            return self._get_nations()
        if action in ('get_tree', 'select_nation'):
            return self._load_tree(payload.get('nation') or self._currentNation)
        if action == 'unlock':
            ItemsActionsFactory.doAction(
                ItemsActionsFactory.UNLOCK_ITEM,
                int(payload.get('itemCD', 0)),
                int(payload.get('parentID', 0)),
                int(payload.get('unlockIdx', -1)),
                int(payload.get('xpCost', 0))
            )
            return {'accepted': True}
        if action in ('buy', 'restore'):
            ItemsActionsFactory.doAction(
                ItemsActionsFactory.BUY_VEHICLE,
                int(payload.get('itemCD', 0))
            )
            return {'accepted': True}
        if action == 'compare':
            self.cmpBasket.addVehicle(int(payload.get('vehCD', 0)))
            return {'accepted': True}
        if action == 'research':
            veh_cd = int(payload.get('vehCD', 0))
            exit_event = events.LoadViewEvent(
                VIEW_ALIAS.LOBBY_TECHTREE,
                ctx={'nation': self._currentNation}
            )
            load_event = events.LoadViewEvent(
                VIEW_ALIAS.LOBBY_RESEARCH,
                ctx={'rootCD': veh_cd, 'exit': exit_event}
            )
            self.fireEvent(load_event, scope=EVENT_BUS_SCOPE.LOBBY)
            return {'accepted': True}
        if action == 'close':
            self.onCloseView()
            return {'accepted': True}
        if action == 'refresh':
            return self._load_tree(self._currentNation)
        raise ValueError('Unknown HTML Tech Tree action: %s' % action)

    def redraw(self):
        self._refresh_tree()

    def invalidateCredits(self):
        self._refresh_tree()

    def invalidateGold(self):
        self._refresh_tree()

    def invalidateFreeXP(self):
        self._refresh_tree()

    def invalidateElites(self, elites):
        self._refresh_tree()

    def invalidateVTypeXP(self, xps):
        self._refresh_tree()

    def invalidateUnlocks(self, unlocks):
        self._refresh_tree()

    def invalidateInventory(self, data):
        self._refresh_tree()

    def invalidatePrbState(self):
        self._refresh_tree()

    def invalidateDiscounts(self, data):
        self._refresh_tree()

    def invalidateVehLocks(self, locks):
        self._refresh_tree()

    def invalidateWalletStatus(self, status):
        self._refresh_tree()

    def invalidateRent(self, vehicles):
        self._refresh_tree()

    def invalidateRestore(self, vehicles):
        self._refresh_tree()

    def invalidateVehCompare(self):
        self._refresh_tree()

    def _populate(self):
        self.browserCtrl.addFilterHandler(self._filterHandler)
        self._listener.startListen(self)
        super(HTMLTechTreeView, self)._populate()

    def _dispose(self):
        try:
            self.browserCtrl.removeFilterHandler(self._filterHandler)
        except Exception:
            pass
        try:
            self._listener.stopListen()
        except Exception:
            pass
        if self._data is not None:
            self._data.clear(full=True)
            self._data = None
        super(HTMLTechTreeView, self)._dispose()


def _install_hook():
    try:
        import gui.Scaleform.daapi.view.lobby.techtree as tech_tree_package
        if getattr(tech_tree_package, '_html_techtree_installed', False):
            return
        original_get_view_settings = tech_tree_package.getViewSettings

        def get_view_settings():
            settings = list(original_get_view_settings())
            if not settings:
                return tuple(settings)
            settings[0] = ConditionalViewSettings(
                VIEW_ALIAS.LOBBY_TECHTREE,
                lambda: HTMLTechTreeView,
                'browserView.swf',
                ViewTypes.LOBBY_SUB,
                None,
                VIEW_ALIAS.LOBBY_TECHTREE,
                ScopeTemplates.DEFAULT_SCOPE,
                True
            )
            return tuple(settings)

        tech_tree_package.getViewSettings = get_view_settings
        tech_tree_package._html_techtree_installed = True
    except Exception:
        from debug_utils import LOG_CURRENT_EXCEPTION
        LOG_CURRENT_EXCEPTION()


_install_hook()
