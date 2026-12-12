(function () {
  'use strict';
  var FLAGS = {
    LOCKED:1, NEXT_2_UNLOCK:2, UNLOCKED:4, ENOUGH_XP:8, ENOUGH_MONEY:16, SHOP_ACTION:4096,
    IN_INVENTORY:32, ELITE:128, PREMIUM:256, SELECTED:512,
    RESTORE_AVAILABLE:262144, RENT_AVAILABLE:524288, NOT_CLICKABLE:8388608,
    ANNOUNCEMENT:16777216
  };
  var SHORT_NAMES = {
    ussr:'USSR',germany:'GERMANY',usa:'USA',france:'FRANCE',uk:'UK',
    czech:'CZECH',sweden:'SWEDEN',china:'CHINA',japan:'JAPAN',
    italy:'ITALY',poland:'POLAND'
  };
  var LEVEL_IMAGES = {
    '1':16,'2':18,'3':20,'4':22,'5':24,
    '6':26,'7':28,'8':30,'9':32,'10':34
  };
  var state = {nations:[],nation:null,tree:null,nodes:[],requests:{},nextId:1,selectedNode:null};
  var stage = document.getElementById('stage');
  var viewport = document.getElementById('tree-viewport');
  var plane = document.getElementById('tree-plane');
  var lines = document.getElementById('tree-lines');
  var nodeLayer = document.getElementById('tree-nodes');
  var levelLayer = document.getElementById('tree-levels');
  var tabs = document.getElementById('nation-tabs');
  var header = document.getElementById('header');
  var tooltip = document.getElementById('tooltip');

  function request(action, payload, callback) {
    var id = String(state.nextId++);
    if (callback) state.requests[id] = callback;
    var params = 'wot_client_param=html_techtree&action=' + encodeURIComponent(action) +
      '&id=' + encodeURIComponent(id) +
      '&payload=' + encodeURIComponent(JSON.stringify(payload || {}));
    var frame = document.createElement('iframe');
    frame.style.display = 'none';
    frame.setAttribute('aria-hidden', 'true');
    document.body.appendChild(frame);
    frame.src = 'http://wot-techtree.local/?' + params;
    window.setTimeout(function () {
      if (frame.parentNode) frame.parentNode.removeChild(frame);
    }, 350);
  }

  function reportError(level, message) {
    try { request('log', {level:level, message:String(message)}); } catch (ignore) {}
  }

  function receive(message) {
    if (typeof message === 'string') {
      try {
        message = JSON.parse(message);
      } catch (error) {
        reportError('ERROR', 'CEF JS MESSAGE JSON PARSE FAILED: ' + String(error) +
          '; payload=' + message.slice(0, 512));
        return;
      }
    }
    if (!message || typeof message !== 'object') {
      reportError('ERROR', 'CEF JS MESSAGE REJECTED: expected an object, received ' +
        (message === null ? 'null' : typeof message));
      return;
    }
    if (message.type === 'push' && message.event === 'tree') {
      var pushData = message.data || {};
      var pushTree = pushData.tree || {};
      var pushNodes = pushTree.nodes || [];
      reportError('INFO', 'CEF JS MESSAGE RECEIVED type=push event=tree nation=' +
        String(pushData.nation || '') + ' nodes=' + String(pushNodes.length));
      drawTree(message.data);
      return;
    }
    if (message.type !== 'response') {
      reportError('WARNING', 'CEF JS MESSAGE IGNORED: unknown message type=' +
        String(message.type));
      return;
    }

    var requestId = String(message.id);
    var callback = state.requests[requestId];
    delete state.requests[requestId];

    if (!message.ok) {
      var errorText = message.error || 'unknown Python-side error';
      reportError('ERROR', 'CEF JS RESPONSE FAILED action=' + String(message.action) +
        ' id=' + requestId + ' error=' + String(errorText));
      showError(errorText);
      return;
    }

    if (message.action !== 'log') {
      reportError('INFO', 'CEF JS RESPONSE RECEIVED action=' + String(message.action) +
        ' id=' + requestId + ' ok=true callback=' + String(!!callback));
    }

    if (callback) {
      try {
        callback(message.data);
      } catch (error) {
        reportError('ERROR', 'CEF JS REQUEST CALLBACK FAILED action=' +
          String(message.action) + ' id=' + requestId + ': ' +
          String(error && error.stack ? error.stack : error));
        throw error;
      }
    }
    if (message.action === 'get_nations') {
      state.nations = message.data.nations || [];
      renderTabs();
      var selected = message.data.selected;
      var exists = false;
      for (var i = 0; i < state.nations.length; i++) {
        if (state.nations[i].id === selected) exists = true;
      }
      reportError('INFO', 'CEF JS NATIONS INITIALIZED count=' +
        String(state.nations.length) + ' selected=' + String(selected));
      selectNation(exists ? selected : (state.nations.length ? state.nations[0].id : null));
    }
    if (message.action === 'get_tree' || message.action === 'select_nation' || message.action === 'refresh') {
      var responseData = message.data || {};
      var responseTree = responseData.tree || {};
      var responseNodes = responseTree.nodes || [];
      reportError('INFO', 'CEF JS TREE DATA RECEIVED action=' +
        String(message.action) + ' nation=' + String(responseData.nation || '') +
        ' nodes=' + String(responseNodes.length));
      drawTree(message.data);
    }
    if (message.action === 'unlock' || message.action === 'buy' ||
        message.action === 'restore' || message.action === 'compare') {
      request('refresh', {});
    }
  }

  window.__wotTreeReceive = receive;
  window.addEventListener('message', function (event) {
    receive(event.data);
  }, false);
  window.onerror = function (message, source, line, column, error) {
    var details = String(message) + ' at ' + String(source) + ':' +
      String(line) + ':' + String(column);
    if (error && error.stack) details += '\n' + error.stack;
    reportError('ERROR', 'CEF JS UNCAUGHT ERROR: ' + details);
    var failure = document.getElementById('load-error');
    if (failure) {
      failure.style.display = 'block';
      failure.appendChild(document.createTextNode(details));
    }
    return false;
  };
  window.addEventListener('unhandledrejection', function (event) {
    var reason = event && event.reason;
    var details = reason && reason.stack ? reason.stack : String(reason);
    reportError('ERROR', 'CEF JS UNHANDLED PROMISE REJECTION: ' + details);
  }, false);

  var missingElements = [];
  if (!stage) missingElements.push('#stage');
  if (!viewport) missingElements.push('#tree-viewport');
  if (!plane) missingElements.push('#tree-plane');
  if (!lines) missingElements.push('#tree-lines');
  if (!nodeLayer) missingElements.push('#tree-nodes');
  if (!tabs) missingElements.push('#nation-bar');
  if (!header) missingElements.push('#header');
  if (!tooltip) missingElements.push('#tooltip');
  if (missingElements.length) {
    reportError('ERROR', 'HTML INITIALIZATION FAILED: missing DOM elements ' +
      missingElements.join(', '));
  } else {
    reportError('INFO', 'HTML DOM INITIALIZATION COMPLETE: all required elements found');
  }


  function renderTabs() {
    tabs.innerHTML = '';
    for (var i = 0; i < state.nations.length; i++) {
      (function (nation) {
        var tab = document.createElement('button');
        tab.className = 'nation-tab' + (nation.id === state.nation ? ' selected' : '');
        tab.type = 'button';
        var skin = document.createElement('img');
        skin.className = 'skin';
        skin.src = nation.id === state.nation ?
          'assets/sprites/DefineSprite_9_NationButtonSkinned/39.png' :
          'assets/sprites/DefineSprite_9_NationButtonSkinned/1.png';
        var label = document.createElement('span');
        label.className = 'nation-label';
        label.appendChild(document.createTextNode(SHORT_NAMES[nation.id] || nation.label || nation.id.toUpperCase()));
        tab.appendChild(skin);
        tab.appendChild(label);
        tab.onclick = function () { selectNation(nation.id); };
        tabs.appendChild(tab);
      })(state.nations[i]);
    }
  }

  function selectNation(nation) {
    if (!nation) return;
    state.nation = nation;
    renderTabs();
    request('select_nation', {nation:nation});
  }

  function drawTree(result) {
    if (!result || !result.tree) {
      reportError('ERROR', 'TREE DRAW FAILED: Python response has no tree object; result=' +
        String(result));
      return;
    }
    state.nation = result.nation || state.nation;
    state.tree = result.tree;
    state.nodes = result.tree.nodes || [];
    if (!state.nodes || typeof state.nodes.length !== 'number') {
      reportError('ERROR', 'TREE DRAW FAILED: tree.nodes is not an array; type=' +
        typeof state.nodes);
      state.nodes = [];
    }
    state.selectedNode = null;
    header.innerHTML = escapeHtml((SHORT_NAMES[state.nation] || state.nation || '').toUpperCase());
    renderTabs();
    renderNodes();
    reportError('INFO', 'TREE RENDER COMPLETE nation=' + String(state.nation) +
      ' nodes=' + String(state.nodes.length));
  }

  function nodePosition(node) {
    var p = node.displayInfo && node.displayInfo.position;
    if (!p || p.length < 2) return [0, 0];
    return [Number(p[0]) || 0, Number(p[1]) || 0];
  }

  function statusColor(node) {
    var flags = Number(node.state) || 0;
    return (flags & FLAGS.LOCKED) && !(flags & FLAGS.NEXT_2_UNLOCK) ? '#3b3b39' : '#808080';
  }

  function renderLevelColumns() {
    if (!levelLayer) return;
    levelLayer.innerHTML = '';
    for (var level = 1; level <= 10; level++) {
      var column = document.createElement('div');
      column.className = 'level-column';
      column.style.left = (200 + (level - 1) * 184) + 'px';
      var background = document.createElement('img');
      background.width = 216;
      background.height = 605;
      background.src = level % 2 ?
        'assets/sprites/DefineSprite_14_OddLevelDelimeterBG/1.png' :
        'assets/sprites/DefineSprite_43_EvenLevelDelimeterBG/1.png';
      background.onerror = function () {
        reportError('ERROR', 'LEVEL COLUMN SPRITE FAILED TO LOAD src=' + String(this.src));
        this.style.display = 'none';
      };
      column.appendChild(background);
      var markerId = LEVEL_IMAGES[String(level)];
      if (markerId) {
        var marker = document.createElement('img');
        marker.className = 'level-column-tier';
        marker.src = 'assets/images/' + markerId + '.png';
        marker.onerror = function () {
          reportError('ERROR', 'LEVEL COLUMN TIER FAILED TO LOAD src=' + String(this.src));
          this.style.display = 'none';
        };
        column.appendChild(marker);
      }
      levelLayer.appendChild(column);
    }
    reportError('INFO', 'SWF LEVEL DELIMITERS RENDERED count=10 origin=200 step=184 size=216x605');
  }

  function renderNodes() {
    var maxX = 0, maxY = 0, i, node, pos;
    for (i = 0; i < state.nodes.length; i++) {
      pos = nodePosition(state.nodes[i]);
      if (pos[0] > maxX) maxX = pos[0];
      if (pos[1] > maxY) maxY = pos[1];
    }
    var width = Math.max(900, maxX + 128);
    var height = Math.max(610, maxY + 54);
    plane.style.width = width + 'px';
    plane.style.height = height + 'px';
    lines.setAttribute('width', width);
    lines.setAttribute('height', height);
    lines.setAttribute('viewBox', '0 0 ' + width + ' ' + height);
    lines.innerHTML = '';
    nodeLayer.innerHTML = '';
    renderLevelColumns();
    var byId = {};
    for (i = 0; i < state.nodes.length; i++) byId[String(state.nodes[i].id)] = state.nodes[i];
    for (i = 0; i < state.nodes.length; i++) drawNodeLines(state.nodes[i], byId);
    for (i = 0; i < state.nodes.length; i++) drawNode(state.nodes[i]);
    var scrollIndex = Number(state.tree.scrollIndex);
    if (scrollIndex >= 0 && scrollIndex < state.nodes.length && viewport.scrollLeft === 0) {
      var target = nodePosition(state.nodes[scrollIndex]);
      if (target[0] > 820) viewport.scrollLeft = Math.max(0, target[0] - 380);
    }
    state.tree.displaySettings = state.tree.displaySettings || {};
  }

  function drawNodeLines(node, byId) {
    var groups = node.displayInfo && node.displayInfo.lines || [];
    var ns = 'http://www.w3.org/2000/svg';
    for (var i = 0; i < groups.length; i++) {
      var group = groups[i];
      var out = group.outPin;
      if (!out || out.length < 2) continue;
      var children = group.inPins || [];
      for (var j = 0; j < children.length; j++) {
        var child = children[j];
        if (!child.inPin || child.inPin.length < 2) continue;
        var points = [out].concat(child.viaPins || []).concat([child.inPin]);
        var d = 'M ' + points[0][0] + ' ' + points[0][1];
        for (var p = 1; p < points.length; p++) d += ' L ' + points[p][0] + ' ' + points[p][1];
        var path = document.createElementNS(ns, 'path');
        path.setAttribute('d', d);
        path.setAttribute('fill', 'none');
        var linked = byId[String(child.childID)];
        path.setAttribute('stroke', linked ? statusColor(linked) : '#3b3b39');
        path.setAttribute('stroke-width', '1');
        path.setAttribute('shape-rendering', 'crispEdges');
        lines.appendChild(path);
      }
    }
  }

  function frameForNode(node) {
    var flags = Number(node.state) || 0;
    if (flags & FLAGS.NEXT_2_UNLOCK) return 49;
    if (flags & FLAGS.IN_INVENTORY) return (flags & FLAGS.PREMIUM) ? 258 : 171;
    if (flags & FLAGS.UNLOCKED) {
      if (flags & FLAGS.ENOUGH_MONEY) return (flags & FLAGS.PREMIUM) ? 131 : 90;
      return (flags & FLAGS.PREMIUM) ? 386 : 343;
    }
    return 1;
  }

  function iconUrl(path) {
    if (!path) return '';
    path = String(path).replace(/\\/g, '/');
    if (path.indexOf('../') === 0) path = path.substring(3);
    if (path.indexOf('maps/') === 0) return '../../../../../../gui/' + path;
    if (path.charAt(0) === '/') return 'file:///' + path.substring(1);
    return '../../../../gui/' + path;
  }

  function nodeAction(node) {
    var f = Number(node.state) || 0;
    if (f & FLAGS.RESTORE_AVAILABLE) return {label:'RESTORE',action:'restore',gold:true};
    if (f & FLAGS.NEXT_2_UNLOCK) {
      var unlock = node.unlockProps || [0,-1,0,[]];
      var xp = Number(unlock[2]) || 0;
      return {label:formatNumber(xp) + ' XP',action:'unlock',gold:false,
        payload:{itemCD:node.id,parentID:unlock[0],unlockIdx:unlock[1],xpCost:unlock[2]}};
    }
    if ((f & FLAGS.UNLOCKED) && !(f & FLAGS.IN_INVENTORY) &&
        ((f & FLAGS.ENOUGH_MONEY) || (f & FLAGS.SHOP_ACTION))) {
      var price = node.shopPrice || [];
      var gold = !!(f & FLAGS.PREMIUM) || (!(Number(price[0]) > 0) && Number(price[1]) > 0);
      var cost = gold ? Number(price[1]) : Number(price[0]);
      return {label:formatNumber(cost) + (gold ? ' G' : ''),action:'buy',gold:gold,
        payload:{itemCD:node.id}};
    }
    return null;
  }

  function drawNode(node) {
    var pos = nodePosition(node);
    var flags = Number(node.state) || 0;
    var box = document.createElement('div');
    box.className = 'tree-node';
    if (flags & FLAGS.LOCKED) box.className += ' locked';
    if (flags & FLAGS.UNLOCKED) box.className += ' unlocked';
    if (flags & FLAGS.ANNOUNCEMENT) box.className += ' announcement';
    box.style.left = pos[0] + 'px';
    box.style.top = pos[1] + 'px';
    box.setAttribute('data-node-id', String(node.id));

    var skin = document.createElement('img');
    skin.className = 'node-skin';
    skin.src = 'assets/nodes/node/' + frameForNode(node) + '.png';
    skin.onerror = function () {
      reportError('ERROR', 'NODE SWF SPRITE FAILED TO LOAD id=' +
        String(node.id) + ' src=' + String(this.src));
      this.style.display = 'none';
    };
    box.appendChild(skin);

    var level = document.createElement('img');
    level.className = 'node-level';
    var levelImage = LEVEL_IMAGES[String(Number(node.level))];
    if (levelImage) {
      level.src = 'assets/images/' + levelImage + '.png';
      level.onerror = function () {
        reportError('ERROR', 'NATIVE TIER IMAGE FAILED TO LOAD level=' +
          String(node.level) + ' src=' + String(this.src));
        this.style.display = 'none';
      };
      box.appendChild(level);
    }

    var name = document.createElement('span');
    name.className = 'node-name';
    name.appendChild(document.createTextNode(node.nameString || node.longName || ''));
    box.appendChild(name);

    var iconPath = iconUrl(node.smallIconPath || node.iconPath);
    if (iconPath) {
      var icon = document.createElement('img');
      icon.className = 'vehicle-icon';
      icon.src = iconPath;
      icon.onerror = function () {
        reportError('WARNING', 'VEHICLE ICON FAILED TO LOAD id=' +
          String(node.id) + ' src=' + String(this.src));
        this.style.display = 'none';
      };
      box.appendChild(icon);
    }

    var xp = document.createElement('span');
    xp.className = 'node-xp';
    if (flags & FLAGS.NEXT_2_UNLOCK) {
      xp.appendChild(document.createTextNode(formatNumber(node.unlockProps && node.unlockProps[2]) + ' XP'));
    } else if (Number(node.earnedXP) > 0) {
      xp.appendChild(document.createTextNode(formatNumber(node.earnedXP) + ' XP'));
    }
    box.appendChild(xp);

    var action = nodeAction(node);
    if (action) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'node-action' + (action.gold ? ' gold' : '');
      button.appendChild(document.createTextNode(action.label));
      button.onclick = (function (nodeData, actionData) {
        return function (event) {
          if (event) { event.preventDefault(); event.stopPropagation(); }
          request(actionData.action, actionData.payload || {itemCD:nodeData.id});
        };
      })(node, action);
      box.appendChild(button);
    }

    box.onclick = (function (nodeData, element) {
      return function (event) {
        if (event && event.target && event.target.className === 'node-action') return;
        selectNode(nodeData, element);
      };
    })(node, box);
    box.ondblclick = (function (nodeData) {
      return function () { request('research', {vehCD:nodeData.id}); };
    })(node);
    box.onmouseover = (function (nodeData) {
      return function (event) { showTooltip(nodeData, event); };
    })(node);
    box.onmousemove = function (event) { moveTooltip(event); };
    box.onmouseout = hideTooltip;
    nodeLayer.appendChild(box);
  }

  function selectNode(node, element) {
    var previous = nodeLayer.querySelector('.tree-node.selected');
    if (previous) previous.className = previous.className.replace(/\sselected/g, '');
    element.className += ' selected';
    state.selectedNode = node.id;
  }

  function showTooltip(node, event) {
    var text = node.longName || node.nameString || '';
    if (node.status) text += '<br>' + escapeHtml(node.status);
    tooltip.innerHTML = escapeHtml(text);
    tooltip.style.display = 'block';
    moveTooltip(event);
  }

  function moveTooltip(event) {
    if (!event) return;
    var x = event.clientX + 14, y = event.clientY + 12;
    if (x + 270 > 1024) x = event.clientX - 275;
    if (y + 90 > 768) y = event.clientY - 90;
    tooltip.style.left = Math.max(2, x) + 'px';
    tooltip.style.top = Math.max(2, y) + 'px';
  }

  function hideTooltip() { tooltip.style.display = 'none'; }

  function showError(text) {
    header.innerHTML = escapeHtml(String(text || 'Tech Tree error'));
  }

  function formatNumber(value) {
    var number = Number(value) || 0;
    var text = String(Math.round(number));
    return text.replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/&/g,'&amp;').replace(/</g,'&lt;')
      .replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
  }

  function fitStage() {
    var viewportWidth = Math.max(1, window.innerWidth || 1024);
    var viewportHeight = Math.max(1, window.innerHeight || 768);
    var scale = viewportHeight / 768;
    var logicalWidth = viewportWidth / scale;
    stage.style.width = logicalWidth + 'px';
    stage.style.transform = 'scale(' + scale + ')';
    var contentWidth = Math.max(0, logicalWidth - 85 - 72);
    viewport.style.width = contentWidth + 'px';
    header.style.width = '80px';
    var caption = document.getElementById('scroll-caption');
    if (caption) caption.style.width = contentWidth + 'px';
    reportError('INFO', 'SWF STAGE FIT viewport=' + viewportWidth + 'x' +
      viewportHeight + ' logical=' + logicalWidth + 'x768 scale=' + scale);
  }
  window.addEventListener('resize', fitStage, false);
  fitStage();

  reportError('INFO', 'HTML TECH TREE PAGE LOADED url=' + window.location.href +
    ' userAgent=' + navigator.userAgent);
  reportError('INFO', 'HTML TECH TREE SWF GEOMETRY treeOriginX=85 nationBar=142x767 nationTab=111x68 rightBar=72x768 nodeCanvas=251x143 nodeBounds=128x36 actionCanvas=114x57 levelColumns=216x605 step=184 tierImages=assets/images/16-34.png');
  reportError('INFO', 'HTML INITIALIZATION: requesting available nations from Python');
  request('get_nations', {});
})();
