# -*- coding: utf-8 -*-
"""HTML replacement for the national Tech Tree screen in World of Tanks 0.9.22.

The native TechTree data model, vehicle actions and update listeners are kept.
Only the LOBBY_TECHTREE view is replaced; LOBBY_RESEARCH remains the stock view.
"""
import json
import os
import urllib
import urlparse
import time
import traceback
import sys


_HTML_LOG_PATH = None


def _game_root():
    """Resolve the actual Client directory from either supported mod location."""
    mods_dir = os.path.dirname(os.path.abspath(__file__))
    install_root = os.path.abspath(os.path.join(
        mods_dir, '..', '..', '..', '..'))
    parent_name = os.path.basename(os.path.dirname(install_root)).lower()
    if parent_name == 'res_mods':
        return os.path.dirname(os.path.dirname(install_root))
    return install_root


def _html_log_path():
    """Return html.log in the World of Tanks Client root, never the drive root."""
    return os.path.join(_game_root(), 'html.log')


def _html_page_path():
    """Find installed HTML Tech Tree page under the active res_mods version."""
    game_root = _game_root()
    relative_page = os.path.join(
        'gui', 'flash', 'techtree', 'html', 'index.html')
    searched = []
    matches = []

    install_root = os.path.abspath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        '..', '..', '..', '..'))
    if os.path.basename(os.path.dirname(install_root)).lower() == 'res_mods':
        candidate = os.path.join(install_root, relative_page)
        searched.append(candidate)
        if os.path.isfile(candidate):
            matches.append(candidate)

    res_mods_root = os.path.join(game_root, 'res_mods')
    if os.path.isdir(res_mods_root):
        try:
            versions = sorted(
                os.listdir(res_mods_root),
                key=lambda value: value.lower(),
                reverse=True)
        except Exception as error:
            _html_log_exception(
                'HTML PAGE SEARCH failed to list res_mods directory=%s' % res_mods_root,
                error)
            versions = []
        for version in versions:
            version_dir = os.path.join(res_mods_root, version)
            if not os.path.isdir(version_dir):
                continue
            candidate = os.path.join(version_dir, relative_page)
            searched.append(candidate)
            if os.path.isfile(candidate) and candidate not in matches:
                matches.append(candidate)

    direct_candidate = os.path.join(game_root, relative_page)
    searched.append(direct_candidate)
    if os.path.isfile(direct_candidate) and direct_candidate not in matches:
        matches.append(direct_candidate)

    if matches:
        selected = matches[0]
        _html_log('HTML PAGE FILE FOUND path=%s size=%s modified=%s candidates=%s' % (
            selected, os.path.getsize(selected),
            time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(os.path.getmtime(selected))),
            repr(matches)))
        page_dir = os.path.dirname(selected)
        resources = (
            'techtree.js',
            'techtree.css',
            os.path.join('assets', 'frames', '1.png'),
            os.path.join('assets', 'nodes', 'node', '1.png'),
            os.path.join('assets', 'sprites', 'DefineSprite_9_NationButtonSkinned', '1.png'),
            os.path.join('assets', 'sprites', 'DefineSprite_48_NationsButtonBarSkinned', '1.png'),
            os.path.join('assets', 'sprites', 'DefineSprite_51_TechTreeRightBG', '1.png'),
            os.path.join('assets', 'sprites', 'DefineSprite_14_OddLevelDelimeterBG', '1.png'),
            os.path.join('assets', 'sprites', 'DefineSprite_43_EvenLevelDelimeterBG', '1.png'),
            os.path.join('assets', 'images', '16.png')
        )
        for resource in resources:
            resource_path = os.path.join(page_dir, resource)
            if os.path.isfile(resource_path):
                _html_log('HTML RESOURCE FOUND path=%s size=%s' % (
                    resource_path, os.path.getsize(resource_path)))
            else:
                _html_log('HTML RESOURCE MISSING path=%s' % resource_path, level='ERROR')
        try:
            stream = open(selected, 'rb')
            try:
                page_source = stream.read()
            finally:
                stream.close()
            for marker in ('techtree.js', 'techtree.css'):
                _html_log('HTML PAGE CHECK marker=%s present=%s' % (
                    marker, marker in page_source))
        except Exception as error:
            _html_log_exception('HTML PAGE CHECK FAILED path=%s' % selected, error)
        return selected

    _html_log(
        'HTML PAGE FILE MISSING game_root=%s res_mods_root=%s searched_paths=%s; '
        'expected install destination is Client\\\\res_mods\\\\<version>\\\\gui\\\\flash\\\\techtree\\\\html\\\\index.html. '
        'Run the project pack/install step before opening the HTML Tech Tree.' % (
            game_root, res_mods_root, repr(searched)),
        level='ERROR')
    return None



def _html_log_fallback(message):
    """Report html.log failures to the regular client python.log."""
    try:
        path = _HTML_LOG_PATH or _html_log_path()
        fallback_path = os.path.join(os.path.dirname(path), 'python.log')
    except Exception:
        fallback_path = os.path.join(os.getcwd(), 'python.log')
    try:
        if isinstance(message, unicode):
            text = message
        elif isinstance(message, str):
            text = message.decode('utf-8', 'replace')
        else:
            text = unicode(message)
        line = u'[%s] [HTML-LOG-FAILURE] %s\n' % (
            time.strftime('%Y-%m-%d %H:%M:%S'), text)
        stream = open(fallback_path, 'ab')
        try:
            stream.write(line.encode('utf-8', 'replace'))
        finally:
            stream.close()
    except Exception:
        pass


def _html_log(message, level='INFO'):
    """Write one UTF-8 diagnostic record; fall back to python.log on failure."""
    try:
        if isinstance(message, unicode):
            text = message
        elif isinstance(message, str):
            text = message.decode('utf-8', 'replace')
        else:
            text = unicode(message)
        timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
        timestamp += '.%03d' % int((time.time() * 1000) % 1000)
        line = u'[%s] [%s] %s\n' % (timestamp, level, text)
        stream = open(_HTML_LOG_PATH or _html_log_path(), 'ab')
        try:
            stream.write(line.encode('utf-8', 'replace'))
        finally:
            stream.close()
    except Exception:
        _html_log_fallback(
            'html.log write failed; message=%r\n%s' % (
                message, traceback.format_exc()))


def _html_log_exception(context, error=None):
    """Record exception type, message, context and the complete traceback."""
    if error is None:
        error = sys.exc_info()[1]
    if error is None:
        error_details = 'exception details unavailable'
    else:
        try:
            error_details = '%s: %s' % (
                error.__class__.__name__, unicode(error))
        except Exception:
            error_details = error.__class__.__name__
    trace = traceback.format_exc()
    if not trace or trace.strip() == 'NoneType: None':
        trace = 'Traceback unavailable (exception was not active).'
    _html_log('%s\nEXCEPTION: %s\n%s' % (
        context, error_details, trace), level='ERROR')


def _html_log_reset():
    """Start a clean diagnostic session every time this hook module is loaded."""
    global _HTML_LOG_PATH
    try:
        _HTML_LOG_PATH = _html_log_path()
        stream = open(_HTML_LOG_PATH, 'wb')
        stream.close()
        _html_log('============================================================')
        _html_log('NEW HTML TECH TREE SESSION')
        _html_log('log reset complete path=%s' % _HTML_LOG_PATH)
        _html_log('module=%s cwd=%s pid=%s python=%s' % (
            os.path.abspath(__file__), os.getcwd(), os.getpid(),
            sys.version.replace('\n', ' ')))
    except Exception:
        _html_log_fallback(
            'FAILED TO INITIALIZE html.log; path=%r\n%s' % (
                _HTML_LOG_PATH, traceback.format_exc()))


_html_log_reset()
_html_log('MODULE LOAD START file=%s' % os.path.abspath(__file__))


_html_log('IMPORT START: loading World of Tanks GUI and Tech Tree dependencies')
try:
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
    _html_log('IMPORT COMPLETE: all GUI, BrowserView and Tech Tree dependencies loaded')
except Exception as error:
    _html_log_exception('IMPORT FAILED while loading GUI / BrowserView / Tech Tree dependencies', error)
    raise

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
    page_path = _html_page_path()
    if page_path is None:
        return None
    normalised_path = page_path.replace('\\', '/')
    url = 'file:///' + urllib.quote(normalised_path, safe='/:')
    _html_log('HTML PAGE URL resolved url=%s' % url)
    return url



class HTMLTechTreeView(BrowserView):
    """BrowserView shell for the national Tech Tree only."""

    cmpBasket = dependency.descriptor(IVehicleComparisonBasket)

    def __init__(self, ctx=None):
        stage = 'normalise view context'
        ctx = {}
        try:
            ctx = dict(ctx or {})
            _html_log('VIEW INIT START ctx=%s' % repr(ctx))
            stage = 'create native NationTreeData'
            self._data = NationTreeData(dumpers.NationObjDumper())
            _html_log('VIEW INIT created NationTreeData=%s' % self._data.__class__.__name__)
            stage = 'create Tech Tree listener'
            self._listener = TTListenerDecorator()
            _html_log('VIEW INIT created TTListenerDecorator=%s' % self._listener.__class__.__name__)
            self._currentNation = None
            self._viewSizeSeen = False
            self._diagnosticBrowser = None
            self._filterHandler = self.__filter_navigation
            self._canBeClosed = True
            self._override = ''
            stage = 'resolve initial nation'
            self._resolve_load_ctx(ctx)
            stage = 'resolve local HTML page URL'
            ctx['url'] = _html_page_url()
            if not ctx.get('url'):
                raise IOError('HTML Tech Tree index.html was not found in the installed res_mods directories')
            ctx.setdefault('returnAlias', VIEW_ALIAS.LOBBY_HANGAR)
            _html_log('VIEW INIT BrowserView context url=%s returnAlias=%s nation=%s' % (
                ctx.get('url'), ctx.get('returnAlias'), self._currentNation))
            stage = 'initialise base BrowserView'
            _html_log('BROWSER VIEW BASE INIT START')
            super(HTMLTechTreeView, self).__init__(ctx)
            _html_log('BROWSER VIEW BASE INIT COMPLETE')
            _html_log('VIEW INIT COMPLETE nation=%s url=%s' % (
                self._currentNation, ctx.get('url')))
        except Exception as error:
            _html_log_exception(
                'VIEW INIT FAILED stage=%s ctx=%s' % (stage, repr(ctx)), error)
            raise

    def viewSize(self, width, height):
        self._viewSizeSeen = True
        _html_log('BROWSER VIEW SIZE CALLBACK received width=%s height=%s; BrowserView will start asynchronous browser creation' % (
            width, height))
        try:
            result = super(HTMLTechTreeView, self).viewSize(width, height)
            _html_log('BROWSER VIEW SIZE CALLBACK dispatched BrowserView.viewSize successfully')
            return result
        except Exception as error:
            _html_log_exception(
                'BROWSER VIEW SIZE CALLBACK FAILED width=%s height=%s; BrowserView could not start browser creation' % (
                    width, height),
                error)
            raise

    def _BrowserView__configureBrowser(self):
        """Observe the underlying WebBrowser after BrowserView finishes async setup."""
        stage = 'call BrowserView browser configuration'
        try:
            BrowserView._BrowserView__configureBrowser(self)
            browser = getattr(self, '_BrowserView__browser', None)
            if browser is None:
                _html_log('CEF BROWSER CONFIGURE COMPLETE browser=None; BrowserController did not return a browser')
                return
            _html_log('CEF BROWSER CONFIGURE COMPLETE browser=%s hasBrowser=%s url=%s baseUrl=%s' % (
                type(browser).__name__,
                getattr(browser, 'hasBrowser', None),
                getattr(browser, 'url', None),
                getattr(browser, 'baseUrl', None)))
            if browser is self._diagnosticBrowser:
                return
            self._detach_browser_diagnostics()
            browser.onLoadStart += self._on_browser_load_start
            browser.onLoadEnd += self._on_browser_load_end
            browser.onReadyToShowContent += self._on_browser_dom_ready
            self._diagnosticBrowser = browser
            _html_log('CEF BROWSER EVENT HANDLERS ATTACHED')
        except Exception as error:
            _html_log_exception('CEF BROWSER CONFIGURE FAILED stage=%s' % stage, error)
            raise

    def _on_browser_load_start(self, url):
        _html_log('CEF MAIN FRAME LOAD START url=%s' % url)

    def _on_browser_load_end(self, url, is_loaded=True, http_status_code=None):
        _html_log('CEF MAIN FRAME LOAD END url=%s is_loaded=%s http_status=%s' % (
            url, is_loaded, http_status_code),
            level='INFO' if is_loaded and not (http_status_code and http_status_code >= 400) else 'ERROR')

    def _on_browser_dom_ready(self, url):
        _html_log('CEF DOM READY url=%s' % url)

    def _detach_browser_diagnostics(self):
        browser = getattr(self, '_diagnosticBrowser', None)
        if browser is None:
            return
        for event_name, handler in (
                ('onLoadStart', self._on_browser_load_start),
                ('onLoadEnd', self._on_browser_load_end),
                ('onReadyToShowContent', self._on_browser_dom_ready)):
            try:
                getattr(browser, event_name).__isub__(handler)
            except Exception as error:
                _html_log_exception('CEF BROWSER EVENT DETACH FAILED event=%s' % event_name, error)
        self._diagnosticBrowser = None
        _html_log('CEF BROWSER EVENT HANDLERS DETACHED')

    def _resolve_load_ctx(self, ctx):
        nation = ctx.get('nation')
        _html_log('NATION INIT requested=%s available_indices=%s' % (
            nation, sorted(nations.INDICES.keys())))
        try:
            if nation in nations.INDICES:
                SelectedNation.select(nations.INDICES[nation])
                _html_log('NATION INIT selected requested nation=%s index=%s' % (
                    nation, nations.INDICES[nation]))
            else:
                SelectedNation.byDefault()
                _html_log('NATION INIT requested nation unavailable; selected client default')
            self._currentNation = SelectedNation.getName()
            _html_log('NATION INIT resolved current nation=%s' % self._currentNation)
        except Exception as error:
            _html_log_exception(
                'NATION INIT FAILED requested=%s; SelectedNation could not resolve the startup nation' % nation,
                error)
            self._currentNation = None
            raise

    def _get_override(self):
        try:
            width, height = GUI.screenResolution()
            _html_log('DISPLAY screen resolution width=%s height=%s' % (width, height))
        except Exception as error:
            height = 768
            _html_log_exception(
                'DISPLAY screenResolution failed; using fallback height=768 for layout decision',
                error)
        override = ''
        try:
            ticker = self.app.varsManager.isShowTicker()
            _html_log('DISPLAY ticker visible=%s' % ticker)
        except Exception as error:
            ticker = False
            _html_log_exception(
                'DISPLAY ticker state lookup failed; assuming ticker is hidden',
                error)
        if height < 768 or (ticker and height == 768):
            override = 'height_less_768'
        self._override = override
        _html_log('DISPLAY layout override=%s (height=%s ticker=%s)' % (
            override or 'none', height, ticker))
        return override

    def _get_nations(self):
        _html_log('GET NATIONS START')
        available = g_techTreeDP.getAvailableNations()
        _html_log('GET NATIONS available=%s count=%s' % (
            repr(available), len(available) if available is not None else 0))
        selected = self._currentNation
        if selected not in available:
            try:
                selected = SelectedNation.getName()
            except Exception as error:
                _html_log_exception(
                    'GET NATIONS SelectedNation.getName failed; using first available nation',
                    error)
                selected = available[0] if available else None
        result = {
            'nations': [{'id': name, 'label': name.upper()} for name in available],
            'selected': selected
        }
        _html_log('GET NATIONS COMPLETE selected=%s returned=%s' % (
            selected, len(result['nations'])))
        return result

    def _load_tree(self, nation):
        _html_log('TREE LOAD START requested_nation=%s' % nation)
        available = g_techTreeDP.getAvailableNations()
        _html_log('TREE LOAD available_nations=%s' % repr(available))
        if nation not in available or nation not in nations.INDICES:
            error = ValueError('Nation is not available in this client: %s (available=%s)' % (
                nation, repr(available)))
            _html_log_exception(
                'TREE LOAD VALIDATION FAILED: requested nation is not present in the client Tech Tree data',
                error)
            raise error
        self._currentNation = nation
        _html_log('TREE LOAD selecting nation=%s index=%s' % (
            nation, nations.INDICES[nation]))
        try:
            SelectedNation.select(nations.INDICES[nation])
        except Exception as error:
            _html_log_exception('TREE LOAD FAILED while selecting nation=%s index=%s' % (
                nation, nations.INDICES[nation]), error)
            raise
        override = self._get_override()
        _html_log('TREE LOAD calling NationTreeData.load nation=%s override=%s' % (
            nation, override or 'none'))
        try:
            self._data.load(nations.INDICES[nation], override=override)
        except Exception as error:
            _html_log_exception(
                'TREE LOAD FAILED inside NationTreeData.load nation=%s index=%s override=%s' % (
                    nation, nations.INDICES[nation], override),
                error)
            raise
        _html_log('TREE LOAD NationTreeData.load completed nation=%s' % nation)
        _html_log('TREE LOAD serialising NationTreeData.dump nation=%s' % nation)
        try:
            tree = _json_safe(self._data.dump())
        except Exception as error:
            _html_log_exception('TREE LOAD FAILED while dumping / converting native tree data to JSON-safe values nation=%s' % nation,
                                error)
            raise
        if not isinstance(tree, dict):
            _html_log('TREE LOAD WARNING: dump did not produce a dictionary; type=%s' % (
                type(tree).__name__), level='WARNING')
        nodes = tree.get('nodes', []) if isinstance(tree, dict) else []
        node_count = len(nodes) if isinstance(nodes, (list, tuple)) else 'unknown'
        _html_log('TREE LOAD COMPLETE nation=%s nodes=%s tree_type=%s' % (
            nation, node_count, type(tree).__name__))
        return {
            'nation': nation,
            'tree': tree
        }

    def _send(self, message):
        message_type = message.get('type') if isinstance(message, dict) else type(message).__name__
        action = message.get('action') if isinstance(message, dict) else None
        request_id = message.get('id') if isinstance(message, dict) else None
        event = message.get('event') if isinstance(message, dict) else None
        try:
            encoded = json.dumps(_json_safe(message), ensure_ascii=True)
        except Exception as error:
            _html_log_exception(
                'CEF SEND SERIALIZATION FAILED type=%s action=%s id=%s; message could not be converted to JSON' % (
                    message_type, action, request_id),
                error)
            return
        browser = getattr(self, '_BrowserView__browser', None)
        if browser is None:
            _html_log(
                'CEF SEND SKIPPED type=%s action=%s id=%s event=%s; BrowserView.__browser is None (browser not created or already disposed)' % (
                    message_type, action, request_id, event),
                level='ERROR')
            return
        if not hasattr(browser, 'sendMessage'):
            _html_log(
                'CEF SEND FAILED type=%s action=%s id=%s; browser wrapper %s has no sendMessage method' % (
                    message_type, action, request_id, type(browser).__name__),
                level='ERROR')
            return
        _html_log('CEF SEND START type=%s action=%s id=%s event=%s bytes=%s browser=%s' % (
            message_type, action, request_id, event, len(encoded), type(browser).__name__))
        try:
            browser.sendMessage(encoded)
            _html_log('CEF SEND CALL RETURNED type=%s action=%s id=%s bytes=%s; this confirms the Python call returned, not that JavaScript consumed the message' % (
                message_type, action, request_id, len(encoded)))
        except Exception as error:
            _html_log_exception(
                'CEF SEND EXCEPTION type=%s action=%s id=%s browser=%s' % (
                    message_type, action, request_id, type(browser).__name__),
                error)

    def _refresh_tree(self, reason='unspecified'):
        _html_log('TREE REFRESH requested reason=%s nation=%s' % (
            reason, self._currentNation))
        if not self._currentNation:
            _html_log(
                'TREE REFRESH SKIPPED reason=%s; no current nation has been selected' % reason,
                level='WARNING')
            return
        try:
            result = self._load_tree(self._currentNation)
            self._send({'type': 'push', 'event': 'tree', 'data': result})
            _html_log('TREE REFRESH COMPLETE reason=%s nation=%s' % (
                reason, self._currentNation))
        except Exception as error:
            _html_log_exception(
                'TREE REFRESH FAILED reason=%s nation=%s' % (
                    reason, self._currentNation),
                error)
            try:
                from debug_utils import LOG_CURRENT_EXCEPTION
                LOG_CURRENT_EXCEPTION()
            except Exception as logging_error:
                _html_log_exception(
                    'debug_utils.LOG_CURRENT_EXCEPTION also failed while reporting tree refresh error',
                    logging_error)

    def __filter_navigation(self, url, tags):
        bridge_candidate = 'wot-techtree.local' in url or 'wot_client_param' in url
        if bridge_candidate:
            _html_log('CEF BRIDGE NAVIGATION SEEN url=%s tags=%s expected_tag=%s matched=%s' % (
                url, repr(tags), _QUERY_TAG, _QUERY_TAG in tags))
        if _QUERY_TAG not in tags:
            if bridge_candidate:
                _html_log('CEF BRIDGE NAVIGATION TAG MISMATCH url=%s tags=%s' % (
                    url, repr(tags)), level='ERROR')
            return BrowserFilterResult()
        _html_log('CEF NAVIGATION INTERCEPTED url=%s tags=%s' % (url, repr(tags)))
        try:
            parsed = urlparse.urlparse(url)
            params = urlparse.parse_qs(parsed.query)
            action = params.get('action', [''])[0]
            request_id = params.get('id', [''])[0]
            raw_payload = params.get('payload', ['{}'])[0]
            _html_log('CEF REQUEST PARSED path=%s action=%s id=%s query_keys=%s payload_bytes=%s' % (
                parsed.path, action, request_id, sorted(params.keys()), len(raw_payload)))
            try:
                payload = json.loads(raw_payload) if raw_payload else {}
            except Exception as error:
                _html_log_exception(
                    'CEF REQUEST JSON DECODE FAILED action=%s id=%s raw_payload=%r' % (
                        action, request_id, raw_payload),
                    error)
                payload = {}
            _html_log('DISPATCH START action=%s id=%s payload_type=%s payload=%s' % (
                action, request_id, type(payload).__name__, repr(payload)))
            try:
                data = self.__dispatch(action, payload)
                _html_log('DISPATCH COMPLETE action=%s id=%s result_type=%s' % (
                    action, request_id, type(data).__name__))
                self._send({
                    'type': 'response',
                    'id': request_id,
                    'action': action,
                    'ok': True,
                    'data': data
                })
            except Exception as error:
                _html_log_exception(
                    'DISPATCH FAILED action=%s id=%s payload=%s' % (
                        action, request_id, repr(payload)),
                    error)
                try:
                    from debug_utils import LOG_CURRENT_EXCEPTION
                    LOG_CURRENT_EXCEPTION()
                except Exception as logging_error:
                    _html_log_exception(
                        'debug_utils.LOG_CURRENT_EXCEPTION failed while reporting dispatch error',
                        logging_error)
                self._send({
                    'type': 'response',
                    'id': request_id,
                    'action': action,
                    'ok': False,
                    'error': unicode(error)
                })
            _html_log('CEF NAVIGATION BLOCKED after Python dispatch action=%s id=%s' % (
                action, request_id))
            return BrowserFilterResult(stopNavigation=True)
        except Exception as error:
            _html_log_exception('CEF NAVIGATION FILTER FAILED url=%s tags=%s' % (
                url, repr(tags)), error)
            return BrowserFilterResult(stopNavigation=True)

    def __dispatch(self, action, payload):
        if action == 'log':
            _html_log('javascript %s: %s' % (
                payload.get('level', 'INFO'), payload.get('message', '')))
            return {'accepted': True}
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
            _html_log('open research view vehicleCD=%s' % veh_cd)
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
        self._refresh_tree('invalidateCredits')

    def invalidateGold(self):
        self._refresh_tree('invalidateGold')

    def invalidateFreeXP(self):
        self._refresh_tree('invalidateFreeXP')

    def invalidateElites(self, elites):
        self._refresh_tree('invalidateElites')

    def invalidateVTypeXP(self, xps):
        self._refresh_tree('invalidateVTypeXP')

    def invalidateUnlocks(self, unlocks):
        self._refresh_tree('invalidateUnlocks')

    def invalidateInventory(self, data):
        self._refresh_tree('invalidateInventory')

    def invalidatePrbState(self):
        self._refresh_tree('invalidatePrbState')

    def invalidateDiscounts(self, data):
        self._refresh_tree('invalidateDiscounts')

    def invalidateVehLocks(self, locks):
        self._refresh_tree('invalidateVehLocks')

    def invalidateWalletStatus(self, status):
        self._refresh_tree('invalidateWalletStatus')

    def invalidateRent(self, vehicles):
        self._refresh_tree('invalidateRent')

    def invalidateRestore(self, vehicles):
        self._refresh_tree('invalidateRestore')

    def invalidateVehCompare(self):
        self._refresh_tree('invalidateVehCompare')

    def _populate(self):
        _html_log('VIEW POPULATE START nation=%s' % self._currentNation)
        try:
            browser_ctrl = getattr(self, 'browserCtrl', None)
            if browser_ctrl is None:
                error = RuntimeError('BrowserView.browserCtrl is None during _populate')
                _html_log_exception('VIEW POPULATE FAILED before filter registration: browser controller is missing', error)
                raise error
            _html_log('VIEW POPULATE browserCtrl=%s' % type(browser_ctrl).__name__)
            _html_log('VIEW POPULATE stage=register navigation filter')
            self.browserCtrl.addFilterHandler(self._filterHandler)
            _html_log('VIEW POPULATE navigation filter registered successfully')
            _html_log('VIEW POPULATE stage=start Tech Tree update listener')
            self._listener.startListen(self)
            _html_log('VIEW POPULATE Tech Tree update listener started successfully')
            _html_log('VIEW POPULATE stage=BrowserView._populate')
            super(HTMLTechTreeView, self)._populate()
            browser = getattr(self, '_BrowserView__browser', None)
            _html_log('VIEW POPULATE base completed browser_ready=%s browser_type=%s viewSize_seen=%s; browser_ready=False is expected until the asynchronous BrowserView.viewSize/load callback completes' % (
                browser is not None,
                type(browser).__name__ if browser is not None else 'None',
                self._viewSizeSeen))
            _html_log('VIEW POPULATE COMPLETE nation=%s' % self._currentNation)
        except Exception as error:
            _html_log_exception(
                'VIEW POPULATE FAILED nation=%s browserCtrl=%s listener=%s' % (
                    self._currentNation,
                    type(getattr(self, 'browserCtrl', None)).__name__,
                    type(getattr(self, '_listener', None)).__name__),
                error)
            raise

    def _dispose(self):
        self._detach_browser_diagnostics()
        browser = getattr(self, '_BrowserView__browser', None)
        _html_log('VIEW DISPOSE START nation=%s viewSize_seen=%s browser_ready=%s browser_type=%s' % (
            self._currentNation, self._viewSizeSeen, browser is not None,
            type(browser).__name__ if browser is not None else 'None'))
        if not self._viewSizeSeen:
            _html_log(
                'VIEW LIFECYCLE ERROR: BrowserView.viewSize was never called; Scaleform did not request browser creation before this view was disposed',
                level='ERROR')
        elif browser is None:
            _html_log(
                'VIEW LIFECYCLE ERROR: BrowserView.viewSize was called but BrowserView.__browser is still None; inspect BrowserController.load / getBrowser and CEF creation logs',
                level='ERROR')
        try:
            _html_log('VIEW DISPOSE stage=remove navigation filter')
            try:
                browser_ctrl = getattr(self, 'browserCtrl', None)
                if browser_ctrl is not None:
                    browser_ctrl.removeFilterHandler(self._filterHandler)
                    _html_log('VIEW DISPOSE navigation filter removed')
                else:
                    _html_log('VIEW DISPOSE navigation filter removal skipped: browserCtrl is None',
                              level='WARNING')
            except Exception as error:
                _html_log_exception('VIEW DISPOSE failed to remove navigation filter', error)
            _html_log('VIEW DISPOSE stage=stop Tech Tree listener')
            try:
                self._listener.stopListen()
                _html_log('VIEW DISPOSE Tech Tree listener stopped')
            except Exception as error:
                _html_log_exception('VIEW DISPOSE failed to stop Tech Tree listener', error)
            _html_log('VIEW DISPOSE stage=clear NationTreeData')
            try:
                if self._data is not None:
                    self._data.clear(full=True)
                    self._data = None
                    _html_log('VIEW DISPOSE NationTreeData cleared')
                else:
                    _html_log('VIEW DISPOSE NationTreeData already None')
            except Exception as error:
                _html_log_exception('VIEW DISPOSE failed to clear NationTreeData', error)
                self._data = None
            _html_log('VIEW DISPOSE stage=BrowserView._dispose')
            super(HTMLTechTreeView, self)._dispose()
            _html_log('VIEW DISPOSE COMPLETE')
        except Exception as error:
            _html_log_exception('VIEW DISPOSE FAILED in BrowserView base disposal', error)
            raise



def _install_hook():
    _html_log('HOOK INSTALL START target=gui.Scaleform.daapi.view.lobby.techtree.getViewSettings')
    try:
        import gui.Scaleform.daapi.view.lobby.techtree as tech_tree_package
        if getattr(tech_tree_package, '_html_techtree_installed', False):
            _html_log(
                'HOOK INSTALL SKIPPED: package marker _html_techtree_installed is already True; another copy of this hook has patched the package',
                level='WARNING')
            return
        original_get_view_settings = tech_tree_package.getViewSettings
        _html_log('HOOK INSTALL found original getViewSettings=%r' % original_get_view_settings)

        def get_view_settings():
            _html_log('HOOK getViewSettings CALLED')
            try:
                settings = list(original_get_view_settings())
                _html_log('HOOK getViewSettings original settings count=%s aliases=%s' % (
                    len(settings),
                    repr([getattr(item, 'alias', None) for item in settings])))
                if not settings:
                    _html_log(
                        'HOOK getViewSettings returned an empty list; nothing can be replaced',
                        level='ERROR')
                    return tuple(settings)
                _html_log('HOOK getViewSettings replacing settings[0] with HTMLTechTreeView')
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
                _html_log('HOOK getViewSettings replacement complete alias=%s' % (
                    VIEW_ALIAS.LOBBY_TECHTREE))
                return tuple(settings)
            except Exception as error:
                _html_log_exception('HOOK getViewSettings FAILED while building/replacing lobby view settings', error)
                raise

        tech_tree_package.getViewSettings = get_view_settings
        tech_tree_package._html_techtree_installed = True
        _html_log('HOOK INSTALL COMPLETE: LOBBY_TECHTREE replaced; LOBBY_RESEARCH remains unchanged')
    except Exception as error:
        _html_log_exception('HOOK INSTALL FAILED: unable to patch Tech Tree package getViewSettings', error)
        try:
            from debug_utils import LOG_CURRENT_EXCEPTION
            LOG_CURRENT_EXCEPTION()
        except Exception as logging_error:
            _html_log_exception('HOOK INSTALL secondary debug_utils logging failure', logging_error)


try:
    _install_hook()
    _html_log('MODULE INITIALIZATION COMPLETE')
except Exception as error:
    _html_log_exception('MODULE INITIALIZATION FAILED while installing HTML Tech Tree hook', error)
    raise
