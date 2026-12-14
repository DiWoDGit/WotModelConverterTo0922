(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const state = {
    tab: "sources", extractCsvExists: false, ids: [], marked: new Set(), selectedSource: null,
    sourceDetail: null, converted: [], validated: [], selectedValidated: null,
    pendingConvertIds: [],
    vehicle: null, editor: null, components: {}, moduleCategory: "chassis",
    moduleIndex: 0, moduleLibrary: [], selectedNation: "usa", techRows: [], techPoolRows: [], techNation: "",
    techLinkSourceId: "", techLinkCategory: "guns", techLinkTargetId: "", techLinkModules: [],
    techIdSlots: Array(256).fill(null), techMode: "add", techConnectionSourceId: "", techPointerStartId: "",
    idSlots: Array(256).fill(null), idVehicles: [], idGridDirty: false,
    collision: null, model: null, copyId: null, deleteId: null, deleteStage: null,
    techSearch: "", techDirty: false, jobKey: "", refreshTimer: null
  };
  const pageTitles = {
    sources: "Источники и конвертация", converted: "Converted archive library",
    validated: "VehicleRes Editor", tech: "Дерево наций", ids: "Внутренние ID · 16×16", packing: "Упаковка"
  };
  const TIER_PRICE_DEFAULTS = {
    1: { credits: 0, gold: 2000, crystal: 1000, experience: 0 },
    2: { credits: 3000, gold: 2500, crystal: 1500, experience: 500 },
    3: { credits: 12000, gold: 3000, crystal: 2000, experience: 3000 },
    4: { credits: 60000, gold: 3500, crystal: 2500, experience: 11000 },
    5: { credits: 300000, gold: 4500, crystal: 3000, experience: 18000 },
    6: { credits: 560000, gold: 6000, crystal: 4500, experience: 29000 },
    7: { credits: 1050000, gold: 8000, crystal: 6000, experience: 44000 },
    8: { credits: 2100000, gold: 11000, crystal: 8000, experience: 65000 },
    9: { credits: 3050000, gold: 17500, crystal: 12000, experience: 77000 },
    10: { credits: 6100000, gold: 25000, crystal: 15000, experience: 90000 }
  };

  function defaultPricesForTier(tier) {
    const level = Math.max(1, Math.min(10, Number(tier) || 1));
    return Object.assign({}, TIER_PRICE_DEFAULTS[level]);
  }

  const stockImages = {
    chassis: "/template/Pz.Kpfw.%20III%20Ausf.%20J_%20обзор,%20характеристики,%20сравнение%20параметров_files/vehiclechassis.png",
    engines: "/template/Pz.Kpfw.%20III%20Ausf.%20J_%20обзор,%20характеристики,%20сравнение%20параметров_files/vehicleengine.png",
    guns: "/template/Pz.Kpfw.%20III%20Ausf.%20J_%20обзор,%20характеристики,%20сравнение%20параметров_files/vehiclegun.png",
    turrets: "/template/Pz.Kpfw.%20III%20Ausf.%20J_%20обзор,%20характеристики,%20сравнение%20параметров_files/vehicleturret.png",
    radios: "/template/Pz.Kpfw.%20III%20Ausf.%20J_%20обзор,%20характеристики,%20сравнение%20параметров_files/vehicleradio.png"
  };

  async function request(url, options = {}) {
    const response = await fetch(url, Object.assign({
      cache: "no-store",
      headers: options.body ? { "Content-Type": "application/json" } : {}
    }, options));
    let payload;
    const type = response.headers.get("content-type") || "";
    if (type.includes("application/json")) payload = await response.json();
    else payload = await response.text();
    if (!response.ok) {
      const error = new Error(payload && payload.error ? payload.error : "HTTP " + response.status);
      error.status = response.status;
      error.payload = payload;
      throw error;
    }
    return payload;
  }

  function post(url, data) {
    return request(url, { method: "POST", body: JSON.stringify(data || {}) });
  }

  function sendClientLog(message, stack = "") {
    try {
      fetch("/api/log", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: String(message || "Browser error"),
          stack: String(stack || ""),
          userAgent: navigator.userAgent
        })
      }).catch(() => {});
    } catch (error) {
      // Logging must not interrupt the editor.
    }
  }

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, character => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[character]);
  }

  function toast(message, type = "info") {
    const item = document.createElement("div");
    item.className = "toast " + (type === "error" ? "error" : type === "success" ? "success" : "");
    item.textContent = message;
    $("#toast-region").appendChild(item);
    setTimeout(() => item.remove(), 4200);
  }

  function setTab(name) {
    if (!pageTitles[name]) return;
    state.tab = name;
    $$(".tab").forEach(button => button.classList.toggle("active", button.dataset.tab === name));
    $$(".view").forEach(view => view.classList.toggle("active", view.id === "view-" + name));
    $("#page-title").textContent = pageTitles[name];
    if (name === "converted") loadConverted();
    if (name === "validated") loadValidatedList();
    if (name === "tech") loadTech();
    if (name === "ids") loadIdGrid();
    if (name === "packing") loadPacking();
  }

  function setText(selector, value) {
    const element = $(selector);
    if (!element) return null;
    element.textContent = value == null ? "" : String(value);
    return element;
  }

  function renderStatus(status) {
    state.extractCsvExists = !!status.extractCsvExists;
    setText("#stat-ids", status.ids);
    setText("#stat-extracted", status.extracted);
    setText("#stat-converted", status.converted);
    setText("#stat-validated", status.validated);
    setText("#converted-total", status.converted + " MACHINES");
    setText("#validated-total", status.vehicleRes + " MACHINES");
    const settings = status.settings || {};
    setText("#packing-destination", (settings.legacy_client || "") + "/res_mods/0.9.22.0.1");
    setText("#path-label", (settings.ru_client || "") + "  ·  " + (settings.eu_client || ""));
    const serverDot = $("#server-dot");
    if (serverDot) serverDot.classList.add("online");
    setText("#server-label", "Сервер доступен");
  }

  async function refreshStatus() {
    try {
      const status = await request("/api/status");
      renderStatus(status);
      renderJob(status.job || {});
      return status;
    } catch (error) {
      const serverDot = $("#server-dot");
      if (serverDot) serverDot.className = "status-dot error";
      setText("#server-label", "Нет соединения");
      setText("#path-label", error.message);
      return null;
    }
  }

  function renderJob(job) {
    const dot = $("#job-dot");
    if (dot) {
      dot.className = "status-dot " + (job.running ? "running" : job.state === "error" ? "error" : job.state === "done" ? "online" : "");
    }
    setText("#job-label", job.running ? "Выполняется: " + job.name : job.state === "error" ? "Ошибка операции" : job.state === "done" ? "Операция завершена" : "Ожидание операций");
    setText("#job-stage", String(job.state || "idle").toUpperCase());
    const progress = $("#job-progress-bar");
    if (progress) progress.style.width = job.running ? "68%" : job.state === "done" ? "100%" : "0%";
    const log = $("#job-log");
    if (log) {
      const wasAtBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 24;
      log.textContent = job.log && job.log.length ? job.log.join("\n") : job.state === "done" ? "Операция завершена." : "Готов к работе.";
      if (wasAtBottom) log.scrollTop = log.scrollHeight;
    }
    ["#run-extract", "#run-convert", "#run-pack", "#add-tree-to-id-grid", "#extract-tree-valid"].forEach(selector => {
      const element = $(selector);
      if (element) element.disabled = !!job.running;
    });
    setText("#extract-tree-valid", job.running && job.name === "tree-extract-valid"
      ? "Обработка ветки…" : "Обработать ветку → VehicleRes + ID");
    setText("#run-extract", job.running && job.name === "extract" ? "Экстракция…" :
      state.extractCsvExists ? "⌕  Извлечь машины из extract.csv" : "⌕  Создать extract.csv из RU + EU");
    setText("#run-pack", job.running && job.name === "pack" ? "УПАКОВКА…" : "▣  УПАКОВАТЬ");
    const key = String(job.name) + ":" + String(job.state) + ":" + String(job.finished || "");
    if (job.state && !job.running && key !== state.jobKey) {
      state.jobKey = key;
      if (job.state === "done") {
        toast("Операция " + job.name + " завершена.", "success");
        refreshAfterJob(job.name);
      } else if (job.state === "error") {
        toast(job.error || "Операция завершилась с ошибкой.", "error");
      }
    }
  }

  async function refreshAfterJob(name) {
    await refreshStatus();
    if (name === "extract") await loadIds();
    if (name === "convert") {
      await loadIds();
      const completed = new Set(
        state.ids.filter(row => row.converted).map(row => row.id)
      );
      state.pendingConvertIds.forEach(id => {
        if (completed.has(id)) state.marked.delete(id);
      });
      state.pendingConvertIds = [];
      renderIds();
      if (state.tab === "converted") await loadConverted();
    }
    if (name === "pack") await loadPacking();
    if (name === "tree-extract-valid") {
      await loadIds();
      await loadConverted();
      await loadValidatedList();
      await loadTech();
      if (state.tab === "ids" && !state.idGridDirty) await loadIdGrid(state.selectedNation);
    }
    if (name === "convert" && state.tab === "tech") await loadTech();
    if (name === "convert" && state.tab === "ids") await loadIdGrid();
  }

  function sourceStatus(row) {
    if (row.validated) return '<span class="row-state done">Validated · в игре</span>';
    if (row.vehicleRes) return '<span class="row-state done">VehicleRes</span>';
    if (row.converted) return '<span class="row-state done">Converted</span>';
    if (row.extracted) return '<span class="row-state">Extracted</span>';
    return '<span class="row-state">Не извлечена</span>';
  }

  function renderIds() {
    const filter = $("#source-search").value.trim().toLowerCase();
    const rows = state.ids.filter(row => row.id.toLowerCase().includes(filter));
    $("#source-count").textContent = rows.length + " записей";
    $("#source-list").innerHTML = rows.length ? rows.map(row => {
      const selected = row.id === state.selectedSource;
      const marked = state.marked.has(row.id);
      const disabled = !row.extracted;
      return '<div class="vehicle-row ' + (selected ? "selected " : "") + (marked ? "marked" : "") + '" data-source-id="' + esc(row.id) + '">' +
        '<span class="vehicle-id" title="' + esc(row.id) + '">' + esc(row.id) + '</span>' +
        sourceStatus(row) +
        '<span class="row-check"><input type="checkbox" aria-label="Convert ' + esc(row.id) + '" data-convert-id="' + esc(row.id) + '" ' +
        (marked ? "checked " : "") + (disabled ? "disabled" : "") + '></span>' +
        (row.extracted ? '<button class="remove-archive-button" type="button" title="Удалить из Extracted" data-delete-stage="extracted" data-delete-id="' + esc(row.id) + '">×</button>' : '<span></span>') +
        '</div>';
    }).join("") : '<div class="empty-state">По заданному фильтру машины не найдены.</div>';
    $("#source-selected-label").textContent = "Отмечено: " + state.marked.size;
    $("#convert-count").textContent = state.marked.size;
  }

  async function loadIds() {
    try {
      state.ids = await request("/api/vehicles?stage=all");
      const validIds = new Set(state.ids.filter(row => row.extracted).map(row => row.id));
      state.marked = new Set(Array.from(state.marked).filter(id => validIds.has(id)));
      renderIds();
      await refreshStatus();
    } catch (error) {
      toast("Не удалось загрузить список ID: " + error.message, "error");
    }
  }

  function emptySourceDetail() {
    $("#source-id-label").textContent = "NO VEHICLE SELECTED";
    $("#source-name").textContent = "Выберите машину в списке";
    $("#source-short-name").textContent = "—";
    $("#source-description").textContent = "После выбора ID содержимое архива загружается отдельно.";
    $("#source-origin").textContent = "Источник: —";
    $("#source-detail-state").textContent = "Ожидание выбора";
    $("#source-image-frame").innerHTML = '<div class="image-placeholder">SELECT<br>VEHICLE</div>';
    $("#source-convert-flag").checked = false;
    $("#source-convert-flag").disabled = true;
  }

  async function selectSource(id) {
    const row = state.ids.find(item => item.id === id);
    if (!row) return;
    state.selectedSource = id;
    renderIds();
    $("#source-detail-state").textContent = "Загрузка архива…";
    $("#source-name").textContent = "Загрузка…";
    $("#source-id-label").textContent = id;
    $("#source-convert-flag").checked = state.marked.has(id);
    $("#source-convert-flag").disabled = !row.extracted;
    try {
      const detail = await request("/api/detail?id=" + encodeURIComponent(id) + "&stage=extracted");
      state.sourceDetail = detail;
      const editor = detail.editor || {};
      $("#source-name").textContent = editor.name || id;
      $("#source-short-name").textContent = editor.shortName || "—";
      $("#source-description").textContent = editor.description || "Описание отсутствует в исходных данных.";
      $("#source-origin").textContent = "Клиент: " + ((detail.metadata || {}).client || "—") + " · Нация: " + ((detail.metadata || {}).nation || "—");
      $("#source-detail-state").textContent = "Архив загружен";
      const imageFrame = $("#source-image-frame");
      imageFrame.innerHTML = "";
      const image = new Image();
      image.alt = editor.name || id;
      image.src = "/api/image?stage=extracted&id=" + encodeURIComponent(id) +
        (detail.image ? "&member=" + encodeURIComponent(detail.image) : "");
      image.onerror = () => { imageFrame.innerHTML = '<div class="image-placeholder">PREVIEW<br>NOT FOUND</div>'; };
      imageFrame.appendChild(image);
    } catch (error) {
      $("#source-name").textContent = id;
      $("#source-description").textContent = error.message;
      $("#source-detail-state").textContent = "Не удалось прочитать архив";
    }
  }

  async function startExtract() {
    try {
      const result = await post("/api/run/extract", {});
      toast("Экстракция запущена.", "success");
      await refreshStatus();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function runConvert() {
    const ids = Array.from(state.marked);
    if (!ids.length) {
      toast("Сначала отметьте машины флагом Convert.", "info");
      return;
    }
    const alreadyConverted = ids.filter(id => state.ids.some(row => row.id === id && row.converted)).length;
    const warning = alreadyConverted
      ? "\n\nУже Converted: " + alreadyConverted + ". Архивы этих машин будут перезаписаны."
      : "";
    if (!window.confirm("Конвертировать отмеченные машины (" + ids.length + ")?" + warning)) return;
    try {
      await post("/api/run/convert", { ids: ids });
      state.pendingConvertIds = ids.slice();
      toast("Пакетная конвертация запущена.", "success");
      await refreshStatus();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function loadConverted() {
    try {
      state.converted = await request("/api/vehicles?stage=converted");
      renderConverted();
    } catch (error) {
      toast("Ошибка загрузки Converted: " + error.message, "error");
    }
  }

  function renderConverted() {
    const filter = $("#converted-search").value.trim().toLowerCase();
    const rows = state.converted.filter(row =>
      (row.id + " " + row.name + " " + row.shortName).toLowerCase().includes(filter)
    );
    $("#converted-total").textContent = state.converted.length + " MACHINES";
    $("#converted-grid").innerHTML = rows.length ? rows.map(row => {
      const imageUrl = "/api/image?stage=converted&id=" + encodeURIComponent(row.id);
      return '<article class="vehicle-card" data-converted-id="' + esc(row.id) + '">' +
        '<div class="vehicle-card-image"><img loading="lazy" src="' + imageUrl + '" alt="' + esc(row.name) + '" onerror="this.style.display=\'none\'"></div>' +
        '<div class="vehicle-card-body"><div class="vehicle-card-id">' + esc(row.id) + '</div>' +
        '<h3>' + esc(row.name || "Имя не задано") + '</h3>' +
        '<div class="vehicle-card-short">' + esc(row.shortName || "—") + '</div>' +
        '<div class="vehicle-card-description">' + esc(row.description || "Описание отсутствует.") + '</div>' +
        '<div class="vehicle-card-footer"><span class="vehicle-card-tag">CONVERTED</span>' +
        '<button class="button button-secondary button-small" data-copy-id="' + esc(row.id) + '">В VehicleRes</button></div></div>' +
        '<button class="card-remove-button" type="button" title="Удалить из Converted" data-delete-stage="converted" data-delete-id="' + esc(row.id) + '">×</button></article>';
    }).join("") : '<div class="empty-state">В Converted пока нет подходящих архивов.</div>';
  }

  async function copyToValidated(id, overwrite) {
    try {
      const result = await post("/api/vehicle-res/copy", { id: id, overwrite: !!overwrite });
      closeCopyModal();
      toast("Архив " + id + " подготовлен в VehicleRes для модификации.", "success");
      await loadValidatedList();
      await refreshStatus();
      if (state.tab === "tech") await loadTech();
      return result;
    } catch (error) {
      if (error.status === 409) {
        state.copyId = id;
        $("#copy-warning-text").textContent = "VehicleRes/" + id + ".zip уже существует. Заменить редактируемую копию данными из Converted?";
        $("#copy-modal").hidden = false;
        return;
      }
      toast(error.message, "error");
    }
  }

  function closeCopyModal() {
    $("#copy-modal").hidden = true;
    state.copyId = null;
  }

  function openDeleteModal(stage, id) {
    state.deleteStage = stage;
    state.deleteId = id;
    const stageNames = {
      extracted: "Extracted", converted: "Converted", "vehicle-res": "VehicleRes", validated: "VehicleRes"
    };
    $("#delete-warning-text").textContent =
      "Удалить " + id + ".zip из " + (stageNames[stage] || stage) + "?";
    $("#delete-modal").hidden = false;
  }

  function closeDeleteModal() {
    $("#delete-modal").hidden = true;
    state.deleteStage = null;
    state.deleteId = null;
  }

  async function deleteVehicleArchive() {
    if (!state.deleteId || !state.deleteStage) return;
    const id = state.deleteId;
    const stage = state.deleteStage;
    try {
      await post("/api/vehicle/delete", { id: id, stage: stage });
      closeDeleteModal();
      toast("Архив " + id + " удалён из " + stage + ".", "success");
      if (stage === "extracted") {
        state.marked.delete(id);
        if (state.selectedSource === id) {
          state.selectedSource = null;
          state.sourceDetail = null;
          emptySourceDetail();
        }
        await loadIds();
      } else if (stage === "converted") {
        await loadConverted();
        await loadIds();
        await refreshStatus();
      } else {
        if (state.selectedValidated === id) {
          state.selectedValidated = null;
          state.vehicle = null;
          state.editor = null;
        }
        await loadValidatedList();
        await loadIds();
        await refreshStatus();
        if (state.tab === "tech") await loadTech();
      }
      if (state.tab === "packing") await loadPacking();
    } catch (error) {
      toast("Не удалось удалить архив: " + error.message, "error");
    }
  }

  async function loadValidatedList() {
    try {
      state.validated = await request("/api/vehicles?stage=vehicle-res");
      $("#validated-list-count").textContent = state.validated.length + " архивов для редактирования";
      $("#validated-total").textContent = state.validated.length + " MACHINES";
      renderValidatedList();
      renderRegistryTable();
      if (state.selectedValidated && !state.validated.some(row => row.id === state.selectedValidated)) {
        state.selectedValidated = null;
        state.vehicle = null;
      }
      if (!state.selectedValidated && state.validated.length) {
        await loadValidatedVehicle(state.validated[0].id);
      } else if (!state.validated.length) {
        state.vehicle = null;
        state.editor = null;
        renderValidatedEditor();
      }
    } catch (error) {
      toast("Ошибка чтения VehicleRes: " + error.message, "error");
    }
  }

  function renderRegistryTable() {
    const roles = [
      ["lightTank", "Лёгкий танк"], ["mediumTank", "Средний танк"],
      ["heavyTank", "Тяжёлый танк"], ["AT-SPG", "ПТ-САУ"], ["SPG", "САУ"]
    ];
    const nations = [
      ["usa", "США"], ["germany", "Германия"], ["ussr", "СССР"],
      ["china", "Китай"], ["france", "Франция"], ["uk", "Великобритания"],
      ["japan", "Япония"], ["czech", "Чехословакия"], ["sweden", "Швеция"],
      ["poland", "Польша"], ["italy", "Италия"]
    ];
    $("#validated-registry-body").innerHTML = state.validated.length ? state.validated.map(row =>
      '<tr data-registry-id="' + esc(row.id) + '">' +
      '<td><code>' + esc(row.id) + '</code></td>' +
      '<td><input class="registry-text" data-registry-field="name" value="' + esc(row.name || "") + '"></td>' +
      '<td><input class="registry-text" data-registry-field="shortName" value="' + esc(row.shortName || "") + '"></td>' +
      '<td><textarea class="registry-description" rows="1" data-registry-field="description">' + esc(row.description || "") + '</textarea></td>' +
      '<td><input class="registry-text" data-registry-field="technicalId" value="' + esc(row.technicalId || row.id) + '"></td>' +
      '<td><select data-registry-field="role">' + roles.map(item => '<option value="' + item[0] + '" ' + ((row.role || "mediumTank") === item[0] ? "selected" : "") + '>' + item[1] + '</option>').join("") + '</select></td>' +
      '<td><input type="number" min="1" max="11" data-registry-field="tier" value="' + esc(row.tier || 1) + '"></td>' +
      '<td><select data-registry-field="nation">' + nations.map(item => '<option value="' + item[0] + '" ' + ((row.nation || "ussr") === item[0] ? "selected" : "") + '>' + item[1] + '</option>').join("") + '</select></td>' +
      '</tr>'
    ).join("") : '<tr><td colspan="8" class="empty-state">В VehicleRes пока нет машин.</td></tr>';
  }

  async function saveValidatedTable() {
    const rows = $$("#validated-registry-body tr[data-registry-id]");
    if (!rows.length) {
      toast("Нет машин для сохранения.", "info");
      return;
    }
    let saved = 0;
    try {
      for (const row of rows) {
        const editor = {};
        $$("[data-registry-field]", row).forEach(input => {
          const key = input.dataset.registryField;
          editor[key] = key === "tier" ? Number(input.value || 1) : input.value;
        });
        await post("/api/vehicle-res/save", {
          id: row.dataset.registryId, editor: editor
        });
        saved++;
      }
      toast("Строки VehicleRes сохранены: " + saved, "success");
      const selected = state.selectedValidated;
      await loadValidatedList();
      if (selected) await loadValidatedVehicle(selected);
    } catch (error) {
      toast("Сохранено " + saved + " из " + rows.length + ": " + error.message, "error");
    }
  }

  function renderValidatedList() {
    const filter = $("#validated-search").value.trim().toLowerCase();
    const rows = state.validated.filter(row => (row.id + " " + row.name).toLowerCase().includes(filter));
    $("#validated-list").innerHTML = rows.length ? rows.map(row =>
      '<div class="validated-row ' + (row.id === state.selectedValidated ? "active" : "") + '" data-validated-id="' + esc(row.id) + '">' +
      '<div class="validated-row-copy"><strong>' + esc(row.id) + '</strong><span>' + esc(row.name || row.shortName || "Имя не задано") + '</span></div>' +
      '<button class="row-remove-button" type="button" title="Удалить из VehicleRes" data-delete-stage="vehicle-res" data-delete-id="' + esc(row.id) + '">×</button></div>'
    ).join("") : '<div class="empty-state">Машины не найдены.</div>';
  }

    async function loadValidatedVehicle(id, selectedCategory = "chassis", selectedModuleId = "") {
    try {
      state.selectedValidated = id;
      const detail = await request("/api/detail?id=" + encodeURIComponent(id) + "&stage=vehicle-res");
      state.vehicle = detail;
      state.editor = JSON.parse(JSON.stringify(detail.editor || {}));
      state.components = detail.components || {};
      state.moduleCategory = selectedCategory;
      const modules = state.components[selectedCategory] || [];
      const wantedId = String(selectedModuleId || ((state.editor.moduleSelection || {})[selectedCategory] || "")).toLowerCase();
      const selectedIndex = modules.findIndex(item => String(item.id).toLowerCase() === wantedId);
      state.moduleIndex = selectedIndex >= 0 ? selectedIndex : 0;
      const nation = state.editor.nation || "ussr";
      if (state.techNation !== nation) {
        try {
          const tech = await request("/api/tech?nation=" + encodeURIComponent(nation));
          state.techRows = tech.vehicles || [];
          state.techNation = nation;
        } catch (error) {
          state.techRows = [];
          state.techNation = "";
        }
      }
      renderValidatedList();
      renderValidatedEditor();
      await loadModuleLibrary();
    } catch (error) {
      toast("Не удалось открыть " + id + ": " + error.message, "error");
    }
  }






  function setInput(id, value) {
    const input = $("#" + id);
    if (input) input.value = value == null ? "" : value;
  }

  function renderValidatedEditor() {
    const editor = state.editor;
    if (!editor || !state.vehicle) {
      $("#editor-archive-id").textContent = "NO ARCHIVE";
      $("#editor-heading").textContent = "Выберите машину";
      $("#editor-subheading").textContent = "VehicleRes · данные для модификации";
      $("#editor-thumb").innerHTML = '<div class="image-placeholder">—</div>';
      [
        "field-technical-id", "field-name", "field-short-name",
        "field-description", "field-role", "field-tier", "field-nation", "field-currency",
        "field-price-credits", "field-price-gold", "field-price-crystal",
        "field-xp", "field-next", "gun-min", "gun-max", "gun-mount-x", "gun-mount-y", "gun-mount-z", "gun-curve"
      ].forEach(id => setInput(id, ""));
      $("#module-current").textContent = "Выберите машину.";
      $("#module-field-table").innerHTML = '<div class="empty-state">Нет выбранной машины.</div>';
      $("#editor-save-state").textContent = "Нет выбранной машины";
      return;
    }
    $("#editor-archive-id").textContent = "ARCHIVE NAME · " + state.selectedValidated;
    $("#editor-heading").textContent = editor.name || "Имя не задано";
    $("#editor-subheading").textContent = "Текстовые поля и технические ID редактируются отдельно";
    const thumb = $("#editor-thumb");
    thumb.innerHTML = "";
    const img = new Image();
    img.alt = editor.name || state.selectedValidated;
    img.src = "/api/image?stage=vehicle-res&id=" + encodeURIComponent(state.selectedValidated);
    img.onerror = () => { thumb.innerHTML = '<div class="image-placeholder">NO PREVIEW</div>'; };
    thumb.appendChild(img);

    setInput("field-technical-id", editor.technicalId || state.selectedValidated);
    setInput("field-name", editor.name);
    setInput("field-short-name", editor.shortName);
    setInput("field-description", editor.description);
    setInput("field-role", editor.role || "mediumTank");
    setInput("field-tier", editor.tier || 1);
    setInput("field-nation", editor.nation || "ussr");
    const prices = editor.prices || defaultPricesForTier(editor.tier || 1);
    setInput("field-currency", editor.purchaseCurrency || "experience");
    setInput("field-price-credits", prices.credits == null ? 0 : prices.credits);
    setInput("field-price-gold", prices.gold == null ? 0 : prices.gold);
    setInput("field-price-crystal", prices.crystal == null ? 0 : prices.crystal);
    setInput("field-xp", editor.researchExperience == null ? (prices.experience || 0) : editor.researchExperience);
    setInput("field-next", editor.nextVehicleId || "");
    const gun = editor.gunSettings || {};
    setInput("gun-min", gun.minElevation == null ? -5 : gun.minElevation);
    setInput("gun-max", gun.maxElevation == null ? 20 : gun.maxElevation);
    setInput("gun-mount-x", gun.mount && gun.mount.x != null ? gun.mount.x : 0);
    setInput("gun-mount-y", gun.mount && gun.mount.y != null ? gun.mount.y : 0);
    setInput("gun-mount-z", gun.mount && gun.mount.z != null ? gun.mount.z : 0);
    setInput("gun-curve", JSON.stringify(gun.curve || [], null, 2));
    renderModules();
    renderArmor();
    $("#editor-save-state").textContent = "Изменения не сохранены";
  }

  function applyTierPriceDefaults() {
    const tier = Number($("#field-tier").value || 1);
    const prices = defaultPricesForTier(tier);
    setInput("field-price-credits", prices.credits);
    setInput("field-price-gold", prices.gold);
    setInput("field-price-crystal", prices.crystal);
    setInput("field-xp", prices.experience);
    if (state.editor) {
      state.editor.tier = tier;
      state.editor.prices = prices;
      state.editor.researchExperience = prices.experience;
      state.editor.purchaseCurrency = $("#field-currency").value || "experience";
      state.editor.purchasePrice = prices[state.editor.purchaseCurrency] || 0;
    }
    $("#editor-save-state").textContent = "Есть несохранённые изменения";
  }

  function updateEditorFromFields() {
    if (!state.editor) return;
    const editor = state.editor;
    editor.technicalId = $("#field-technical-id").value.trim();
    editor.name = $("#field-name").value;
    editor.shortName = $("#field-short-name").value;
    editor.description = $("#field-description").value;
    editor.role = $("#field-role").value;
    editor.tier = Number($("#field-tier").value || 1);
    editor.nation = $("#field-nation").value;
    editor.purchaseCurrency = $("#field-currency").value || "experience";
    editor.prices = {
      credits: Number($("#field-price-credits").value || 0),
      gold: Number($("#field-price-gold").value || 0),
      crystal: Number($("#field-price-crystal").value || 0),
      experience: Number($("#field-xp").value || 0)
    };
    editor.purchasePrice = Number(editor.prices[editor.purchaseCurrency] || 0);
    editor.textOverrides = ["name", "shortName", "description"];
    editor.researchExperience = Number($("#field-xp").value || 0);
    editor.nextVehicleId = $("#field-next").value.trim();
    editor.gunSettings = editor.gunSettings || {};
    editor.gunSettings.minElevation = Number($("#gun-min").value || 0);
    editor.gunSettings.maxElevation = Number($("#gun-max").value || 0);
    editor.gunSettings.mount = {
      x: Number($("#gun-mount-x").value || 0),
      y: Number($("#gun-mount-y").value || 0),
      z: Number($("#gun-mount-z").value || 0)
    };
    try {
      editor.gunSettings.curve = JSON.parse($("#gun-curve").value || "[]");
      $("#gun-curve").classList.remove("invalid");
    } catch (error) {
      $("#gun-curve").classList.add("invalid");
      throw new Error("Кривая углов орудия содержит некорректный JSON.");
    }
    const category = state.moduleCategory;
    const selected = $("#local-module-record");
    if (selected) {
      const record = currentModuleRecords()[Number(selected.value || 0)];
      if (record) {
        editor.moduleSelection = editor.moduleSelection || {};
        editor.moduleSelection[category] = record.id;
      }
    }
    $("#editor-save-state").textContent = "Есть несохранённые изменения";
  }

  function currentModuleRecords() {
    return (state.components[state.moduleCategory] || []).slice();
  }

  function renderModuleTree() {
    const support = [
      ["hull", "Корпус · параметры машины"],
      ["engines", "Двигатели"],
      ["radios", "Радиостанции"],
      ["fueltanks", "Топливные баки"]
    ];
    const progression = [
      ["chassis", "Ходовая"],
      ["turrets", "Башни"],
      ["guns", "Орудия"],
      ["shells", "Снаряды"]
    ];
    const renderBranch = item => {
      const records = state.components[item[0]] || [];
      const selectedId = String(((state.editor || {}).moduleSelection || {})[item[0]] || "").toLowerCase();
      const nodes = records.length ? records.map((record, index) =>
        '<button class="module-tree-node ' +
        (item[0] === state.moduleCategory && index === state.moduleIndex ? "active " : "") +
        (String(record.id).toLowerCase() === selectedId ? "selected-module" : "") +
        '" data-tree-module="' + item[0] + '" data-tree-index="' + index + '">' +
        '<strong>' + esc(record.name || "Модуль без имени") + '</strong>' +
        '<span>' + esc(record.id) + '</span></button>'
      ).join("") : '<span class="module-tree-empty">Нет извлечённых модулей</span>';
      const icon = stockImages[item[0]] || stockImages.guns;
      return '<section class="module-tree-branch" data-module-branch="' + item[0] + '">' +
        '<div class="module-tree-branch-title"><img src="' + icon + '" alt="">' +
        '<span>' + item[1] + '</span><small>' + records.length + '</small></div>' +
        '<div class="module-tree-nodes">' + nodes + '</div></section>';
    };
    $("#module-tree-grid").innerHTML =
      '<div class="module-tree-support">' + support.map(renderBranch).join("") + '</div>' +
      '<div class="module-tree-progression">' + progression.map((item, index) =>
        (index ? '<span class="module-tree-connector" aria-hidden="true">→</span>' : "") +
        renderBranch(item)
      ).join("") + '</div>';

    const next = String((state.editor || {}).nextVehicleId || "").trim();
    $("#module-tree-next").innerHTML = next
      ? '<span class="tree-arrow">→</span><div><span>СЛЕДУЮЩАЯ ТЕХНИКА</span><strong>' + esc(next) + '</strong></div>'
      : '<span class="tree-arrow muted-arrow">→</span><div><span>СЛЕДУЮЩАЯ ТЕХНИКА</span><strong class="muted">ID не задан</strong></div>';
  }


  function moduleFieldPath(record, field) {
    const path = String(field.xmlPath || "");
    if (path.startsWith("component-xml:")) {
      return "component-xml:" + record.id + ":" + path.slice("component-xml:".length);
    }
    if (path.startsWith("vehicle-xml:")) {
      return "vehicle-xml:" + record.id + ":" + path.slice("vehicle-xml:".length);
    }
    return field.path;
  }

  function renderModuleLinks(record) {
    const panel = $("#module-links-panel");
    if (!panel) return;
    if (!record || !state.editor) {
      panel.innerHTML = '<div class="empty-state">Выберите модуль.</div>';
      return;
    }
    const category = state.moduleCategory;
    const childCategory = category === "turrets" ? "guns" : category === "guns" ? "shells" : "";
    const savedLinks = ((state.editor.moduleLinks || {})[category] || {})[record.id] || {};
    const currentLinks = Array.isArray(savedLinks[childCategory])
      ? savedLinks[childCategory]
      : ((record.links || {})[childCategory] || []);
    let relationMarkup = "";
    if (childCategory) {
      const candidates = state.components[childCategory] || [];
      const options = candidates.map(item =>
        '<option value="' + esc(item.id) + '" ' +
        (currentLinks.some(id => String(id).toLowerCase() === String(item.id).toLowerCase()) ? "selected" : "") +
        '>' + esc(item.name || item.id) + ' · ' + esc(item.id) + '</option>'
      ).join("");
      relationMarkup =
        '<label class="field module-link-field"><span>' +
        (category === "turrets" ? "Орудия, установленные в башне" : "Снаряды, доступные этому орудию") +
        '</span><select multiple data-module-child-category="' + childCategory + '" data-module-parent-id="' + esc(record.id) + '">' +
        options + '</select><small>Можно выбрать несколько записей. Изменения попадут в XML родительского модуля.</small></label>';
    } else {
      relationMarkup = '<div class="module-link-hint">Для башни выбираются орудия, для орудия — снаряды.</div>';
    }

    const unlocks = state.editor.moduleUnlocks || {};
    const selectedUnlock = ((unlocks[category] || {})[record.id]) || "";
    const currentTechId = String(state.editor.technicalId || state.selectedValidated || "").toLowerCase();
    const availableVehicles = (state.techRows || []).filter(item =>
      !!item.hasIdSlot && String(item.technicalId || item.id).toLowerCase() !== currentTechId
    );
    const unlockOptions = availableVehicles.map(item => {
      const technicalId = item.technicalId || item.id;
      return '<option value="' + esc(technicalId) + '" ' +
        (String(technicalId).toLowerCase() === String(selectedUnlock).toLowerCase() ? "selected" : "") +
        '>' + esc(item.name || technicalId) + ' · ' + esc(technicalId) + '</option>';
    }).join("");
    const unlockMarkup =
      '<label class="field module-unlock-field"><span>Какую машину открывает этот модуль</span>' +
      '<select id="module-unlock-select" data-module-parent-id="' + esc(record.id) + '">' +
      '<option value="">Не открывает отдельную машину</option>' + unlockOptions +
      '</select><small>Связь будет добавлена в XML дерева выбранной нации при сборке дерева.</small></label>';
    panel.innerHTML = relationMarkup + unlockMarkup;
  }


      const MODULE_FIELD_DEFINITIONS = {
    common: {
      weight: { label: "Масса модуля", description: "Масса установленного модуля, килограммы.", type: "number", step: "0.01" },
      maxhealth: { label: "Прочность модуля", description: "Максимальное количество очков прочности модуля.", type: "integer", step: "1", min: "0" },
      healthparamsmaxhealth: { label: "Прочность модуля", description: "Максимальное количество очков прочности модуля.", type: "integer", step: "1", min: "0" }
    },
    guns: {
      shotdispersionradius: { label: "Разброс на 100 м", description: "Радиус круга разброса орудия на дистанции 100 метров, метры. Это игровая характеристика точности, а не угол в радианах.", type: "number", step: "0.001", min: "0" },
      aimingtime: { label: "Время сведения", description: "Время сведения прицела, секунды.", type: "number", step: "0.01", min: "0" },
      reloadtime: { label: "Перезарядка", description: "Время перезарядки между выстрелами, секунды.", type: "number", step: "0.01", min: "0" },
      maxammo: { label: "Боекомплект", description: "Максимальное число снарядов, доступных орудию.", type: "integer", step: "1", min: "0" },
      rotationspeed: { label: "Скорость поворота орудия", description: "Скорость вращения орудия, градусы в секунду.", type: "number", step: "0.1", min: "0" },
      turretyawlimits: { label: "Пределы поворота орудия", description: "Два числа: минимальный и максимальный углы горизонтального наведения в градусах. Значения должны идти по возрастанию; полный диапазон около −179…179 означает свободный поворот.", type: "vector" },
      invisibilityfactoratshot: { label: "Маскировка после выстрела", description: "Коэффициент сохранения маскировки после выстрела, доля от 0 до 1.", type: "number", step: "0.001", min: "0", max: "1" },
      shotdispersionfactorsturretrotation: { label: "Разброс при повороте башни", description: "Величина увеличения разброса при вращении башни. Игровой коэффициент точности.", type: "number", step: "0.001", min: "0" },
      shotdispersionfactorsaftershot: { label: "Разброс после выстрела", description: "Коэффициент увеличения разброса после выстрела.", type: "number", step: "0.001", min: "0" },
      shotdispersionfactorswhilegundamaged: { label: "Разброс при повреждении орудия", description: "Коэффициент разброса при повреждённом орудии.", type: "number", step: "0.001", min: "0" },
      shotdispersionfactorsaftershotinburst: { label: "Разброс после выстрела в очереди", description: "Коэффициент увеличения разброса после выстрела внутри очереди.", type: "number", step: "0.001", min: "0" },
      clipcount: { label: "Снарядов в магазине", description: "Количество снарядов в одном магазине.", type: "integer", step: "1", min: "1" },
      cliprate: { label: "Темп стрельбы в магазине", description: "Число выстрелов в минуту внутри магазина; клиент вычисляет интервал как 60 / rate.", type: "number", step: "0.01", min: "0.01" },
      burstcount: { label: "Снарядов в очереди", description: "Количество выстрелов в одной очереди.", type: "integer", step: "1", min: "1" },
      burstrate: { label: "Темп стрельбы в очереди", description: "Число выстрелов в минуту внутри очереди; клиент вычисляет интервал как 60 / rate.", type: "number", step: "0.01", min: "0.01" },
      pitchlimitsminpitch: { label: "Кривая минимального УВН", description: "Кривая угла склонения: пары «доля поворота башни 0–1, угол в градусах». Сохраняйте пары в исходном порядке.", type: "curve" },
      pitchlimitsmaxpitch: { label: "Кривая максимального УВН", description: "Кривая угла возвышения: пары «доля поворота башни 0–1, угол в градусах». Сохраняйте пары в исходном порядке.", type: "curve" }
    },
    gunShots: {
      piercingpower: { label: "Бронепробиваемость", description: "Два значения пробития в миллиметрах: первое для 50 м, второе для 500 м. Клиент линейно интерполирует пробитие между этими дистанциями.", type: "vector" },
      speed: { label: "Скорость снаряда", description: "Начальная скорость полёта снаряда, метры в секунду.", type: "number", step: "0.1", min: "0" },
      gravity: { label: "Гравитация снаряда", description: "Ускорение, используемое при расчёте баллистической траектории, м/с².", type: "number", step: "0.01", min: "0" },
      maxdistance: { label: "Максимальная дальность полёта", description: "Ограничение дальности полёта снаряда, метры.", type: "number", step: "1", min: "0" },
      maxheight: { label: "Максимальная высота полёта", description: "Ограничение высоты баллистической траектории, метры.", type: "number", step: "1", min: "0" }
    },
    engines: {
      power: { label: "Мощность двигателя", description: "Мощность двигателя, лошадиные силы.", type: "number", step: "1", min: "0" },
      firestartingchance: { label: "Вероятность возгорания", description: "Вероятность возгорания двигателя при повреждении. XML хранит долю от 0 до 1, не проценты.", type: "number", step: "0.001", min: "0", max: "1" }
    },
    chassis: {
      maxload: { label: "Грузоподъёмность ходовой", description: "Максимальная допустимая масса установленной конфигурации, килограммы.", type: "number", step: "0.1", min: "0" },
      maxclimbangle: { label: "Максимальный угол подъёма", description: "Предельный угол склона, который может преодолеть машина, градусы. Клиент переводит его в косинус для физического расчёта.", type: "number", step: "0.1", min: "0", max: "90" },
      rotationspeed: { label: "Скорость поворота ходовой", description: "Скорость разворота ходовой части, градусы в секунду.", type: "number", step: "0.1", min: "0" },
      rotationspeedlimit: { label: "Предел скорости поворота", description: "Верхний предел скорости разворота ходовой части, градусы в секунду.", type: "number", step: "0.1", min: "0" },
      shotdispersionfactorsvehiclemovement: { label: "Разброс при движении", description: "Игровой коэффициент увеличения разброса при движении машины. Клиент нормализует входное значение по скорости движения.", type: "number", step: "0.001", min: "0" },
      shotdispersionfactorsvehiclerotation: { label: "Разброс при повороте корпуса", description: "Игровой коэффициент увеличения разброса при вращении корпуса машины.", type: "number", step: "0.001", min: "0" },
      terrainresistance: { label: "Сопротивление грунта", description: "Три коэффициента для мягкого, среднего и твёрдого грунта. Клиент требует неубывающий порядок значений.", type: "vector" }
    },
    turrets: {
      rotationspeed: { label: "Скорость поворота башни", description: "Скорость вращения башни, градусы в секунду.", type: "number", step: "0.1", min: "0" },
      circularvisionradius: { label: "Обзор", description: "Радиус кругового обзора башни, метры.", type: "number", step: "1", min: "0" }
    },
    radios: {
      distance: { label: "Дальность связи", description: "Дальность действия радиостанции, метры.", type: "number", step: "1", min: "0" }
    },
    shells: {
      caliber: { label: "Калибр снаряда", description: "Калибр снаряда, миллиметры. В структуре клиента это характеристика снаряда, а не орудия.", type: "number", step: "0.1", min: "0" },
      kind: { label: "Тип снаряда", description: "Идентификатор игровой разновидности снаряда, например ARMOR_PIERCING, HOLLOW_CHARGE или HIGH_EXPLOSIVE.", type: "text" },
      damagearmor: { label: "Урон по машине", description: "Урон по бронемашине за попадание, единицы прочности.", type: "number", step: "1", min: "0" },
      damagedevices: { label: "Урон по модулям", description: "Урон внутренним и внешним модулям за попадание, единицы прочности.", type: "number", step: "1", min: "0" },
      damage: { label: "Урон", description: "Урон снаряда за попадание, единицы прочности.", type: "number", step: "1", min: "0" },
      explosionradius: { label: "Радиус взрыва", description: "Радиус взрыва фугасного снаряда, метры.", type: "number", step: "0.1", min: "0" },
      explosiondamagefactor: { label: "Множитель урона взрыва", description: "Коэффициент урона фугасного взрыва; при нулевом или отрицательном значении клиент использует настройку из общей конфигурации.", type: "number", step: "0.001", min: "0" },
      explosiondamageabsorptionfactor: { label: "Поглощение урона взрыва", description: "Коэффициент поглощения урона фугасного взрыва; при нулевом или отрицательном значении берётся из общей конфигурации.", type: "number", step: "0.001", min: "0" },
      explosionedgedamagefactor: { label: "Урон по краю взрыва", description: "Коэффициент урона на краю области взрыва. Клиент требует значение меньше 1; при нуле использует общую настройку.", type: "number", step: "0.001", min: "0", max: "0.999" },
      normalizationangle: { label: "Угол нормализации", description: "Угол нормализации бронебойного снаряда, градусы.", type: "number", step: "0.1", min: "0" },
      ricochetangle: { label: "Угол рикошета", description: "Предельный угол рикошета, градусы.", type: "number", step: "0.1", min: "0" },
      piercingpowerlossfactorbydistance: { label: "Потеря пробития на дистанции", description: "Коэффициент снижения бронепробиваемости снаряда с ростом дистанции.", type: "number", step: "0.001", min: "0" },
      stunradius: { label: "Радиус оглушения", description: "Радиус действия оглушения, метры.", type: "number", step: "0.1", min: "0" },
      stunduration: { label: "Длительность оглушения", description: "Базовая длительность оглушения, секунды.", type: "number", step: "0.1", min: "0" },
      guaranteedstunduration: { label: "Гарантированная доля оглушения", description: "Минимальная гарантированная доля базовой длительности оглушения, значение от 0 до 1.", type: "number", step: "0.001", min: "0", max: "1" },
      damagedurationcoeff: { label: "Влияние урона на длительность оглушения", description: "Коэффициент влияния полученного урона на длительность оглушения, доля от 0 до 1.", type: "number", step: "0.001", min: "0", max: "1" },
      guaranteedstuneffect: { label: "Гарантированная сила оглушения", description: "Минимальная гарантированная доля эффекта оглушения, значение от 0 до 1.", type: "number", step: "0.001", min: "0", max: "1" },
      damageeffectcoeff: { label: "Влияние урона на эффект оглушения", description: "Коэффициент влияния полученного урона на силу эффекта оглушения, доля от 0 до 1.", type: "number", step: "0.001", min: "0", max: "1" },
      stunfactor: { label: "Коэффициент оглушения", description: "Множитель эффекта оглушения, доля от 0 до 1.", type: "number", step: "0.001", min: "0", max: "1" },
      hasstun: { label: "Есть оглушение", description: "Включает механику оглушения для данного снаряда.", type: "boolean" }
    }
  };

const MODULE_OPTIONAL_FIELDS = {
    chassis: [
      ["weight","weight[0]","Масса ходовой","Масса ходовой части, кг.","number","0.01","0"],
      ["maxLoad","maxLoad[0]","Грузоподъёмность","Максимальная допустимая масса установленной конфигурации, кг.","number","0.1","0"],
      ["maxClimbAngle","maxClimbAngle[0]","Максимальный угол подъёма","Предельный угол склона, градусы.","number","0.1","0"],
      ["rotationSpeed","rotationSpeed[0]","Скорость поворота","Скорость разворота ходовой, градусы в секунду.","number","0.1","0"],
      ["rotationSpeedLimit","rotationSpeedLimit[0]","Предел скорости поворота","Верхний предел скорости разворота, градусы в секунду.","number","0.1","0"],
      ["terrainResistance","terrainResistance[0]","Сопротивление грунта","Три коэффициента для мягкого, среднего и твёрдого грунта.","vector","",""]
    ],
    engines: [
      ["power","power[0]","Мощность двигателя","Мощность двигателя, лошадиные силы.","number","1","0"],
      ["fireStartingChance","fireStartingChance[0]","Вероятность возгорания","Доля вероятности возгорания двигателя при повреждении, от 0 до 1.","number","0.001","0","1"],
      ["weight","weight[0]","Масса двигателя","Масса двигателя, кг.","number","0.01","0"]
    ],
    turrets: [
      ["weight","weight[0]","Масса башни","Масса башни, кг.","number","0.01","0"],
      ["rotationSpeed","rotationSpeed[0]","Скорость поворота башни","Скорость вращения башни, градусы в секунду.","number","0.1","0"],
      ["circularVisionRadius","circularVisionRadius[0]","Обзор","Радиус кругового обзора башни, метры.","number","1","0"],
      ["maxHealth","maxHealth[0]","Прочность башни","Максимальная прочность башни, очки прочности.","integer","1","0"]
    ],
    guns: [
      ["weight","weight[0]","Масса орудия","Масса орудия, кг.","number","0.01","0"],
      ["reloadTime","reloadTime[0]","Перезарядка","Время перезарядки между выстрелами, секунды.","number","0.01","0"],
      ["aimingTime","aimingTime[0]","Время сведения","Время сведения прицела, секунды.","number","0.01","0"],
      ["maxAmmo","maxAmmo[0]","Боекомплект","Максимальное количество снарядов.","integer","1","0"],
      ["shotDispersionRadius","shotDispersionRadius[0]","Разброс на 100 м","Радиус круга разброса на дистанции 100 метров, метры.","number","0.001","0"],
      ["clipCount","clip[0]/count[0]","Снарядов в магазине","Количество снарядов в одном магазине. Значение больше 1 включает магазин.","integer","1","1"],
      ["clipRate","clip[0]/rate[0]","Темп стрельбы в магазине","Число выстрелов в минуту внутри магазина.","number","0.01","0.01"],
      ["burstCount","burst[0]/count[0]","Снарядов в очереди","Количество выстрелов в одной очереди.","integer","1","1"],
      ["burstRate","burst[0]/rate[0]","Темп стрельбы в очереди","Число выстрелов в минуту внутри очереди.","number","0.01","0.01"],
      ["turretYawLimits","turretYawLimits[0]","Пределы поворота орудия","Два числа: минимальный и максимальный углы горизонтального наведения в градусах.","vector","",""],
      ["minPitch","pitchLimits[0]/minPitch[0]","Кривая минимального УВН","Кривая угла склонения: пары «доля поворота башни 0–1, угол в градусах».","curve","",""],
      ["maxPitch","pitchLimits[0]/maxPitch[0]","Кривая максимального УВН","Кривая угла возвышения: пары «доля поворота башни 0–1, угол в градусах».","curve","",""]
    ],
    radios: [
      ["weight","weight[0]","Масса радиостанции","Масса радиостанции, кг.","number","0.01","0"],
      ["distance","distance[0]","Дальность связи","Дальность действия радиостанции, метры.","number","1","0"]
    ],
    fueltanks: [
      ["weight","weight[0]","Масса топливного бака","Масса топливного бака, кг.","number","0.01","0"]
    ],
    shells: [
      ["caliber","caliber[0]","Калибр снаряда","Калибр снаряда, миллиметры.","number","0.1","0"],
      ["kind","kind[0]","Тип снаряда","Идентификатор игровой разновидности снаряда.","text","",""],
      ["damageArmor","damage[0]/armor[0]","Урон по машине","Урон по бронемашине за попадание.","number","1","0"],
      ["damageDevices","damage[0]/devices[0]","Урон по модулям","Урон внутренним и внешним модулям за попадание.","number","1","0"],
      ["explosionRadius","explosionRadius[0]","Радиус взрыва","Радиус взрыва фугасного снаряда, метры.","number","0.1","0"],
      ["normalizationAngle","normalizationAngle[0]","Угол нормализации","Угол нормализации бронебойного снаряда, градусы.","number","0.1","0"],
      ["ricochetAngle","ricochetAngle[0]","Угол рикошета","Предельный угол рикошета, градусы.","number","0.1","0"],
      ["hasStun","hasStun[0]","Есть оглушение","Включает механику оглушения для данного снаряда.","boolean","",""],
      ["stunRadius","stunRadius[0]","Радиус оглушения","Радиус действия оглушения, метры.","number","0.1","0"],
      ["stunDuration","stunDuration[0]","Длительность оглушения","Базовая длительность оглушения, секунды.","number","0.1","0"]
    ]
  };

  function moduleOptionalFieldSpecs(category, selectedRecord) {
    const specs = (MODULE_OPTIONAL_FIELDS[category] || []).map(field => ({
      name: field[0], path: field[1], label: field[2], description: field[3],
      type: field[4], step: field[5], min: field[6], max: field[7]
    }));
    if (category === "guns") {
      const prefixes = new Set();
      (selectedRecord.fields || []).forEach(field => {
        const path = String(field.xmlPath || field.path || "").replace(/^[^:]+:/, "");
        const match = path.match(/(?:^|\/)(shots\[\d+\]\/[^/]+\[\d+\])(?:\/|$)/i);
        if (match) prefixes.add(match[1]);
      });
      prefixes.forEach(prefix => [
        ["speed","Скорость снаряда","Начальная скорость полёта снаряда, метры в секунду.","number","0.1","0"],
        ["gravity","Гравитация снаряда","Ускорение баллистической траектории, м/с².","number","0.01","0"],
        ["maxDistance","Максимальная дальность полёта","Ограничение дальности полёта снаряда, метры.","number","1","0"],
        ["maxHeight","Максимальная высота полёта","Ограничение высоты полёта снаряда, метры.","number","1","0"],
        ["piercingPower","Бронепробиваемость","Два значения пробития в миллиметрах: для 50 и 500 метров. Клиент интерполирует по дистанции.","vector","",""]
      ].forEach(field => specs.push({
        name:field[0],path:prefix+"/"+field[0]+"[0]",label:field[1],
        description:field[2],type:field[3],step:field[4],min:field[5]
      })));
    }
    const existing = new Set((selectedRecord.fields || []).map(field =>
      String(field.xmlPath || field.path || "").replace(/^[^:]+:/, "").toLowerCase()
    ));
    return specs.filter(field => !existing.has(String(field.path).toLowerCase()));
  }

    function normalizeModuleFieldName(value) {
    return String(value || "").replace(/[^a-z0-9]/gi, "").toLowerCase();
  }

  function moduleFieldDefinition(category, field) {
    const rawPath = String(field.xmlPath || field.path || "").replace(/^[^:]+:/, "");
    const segments = rawPath.split("/").map(part => part.replace(/\[\d+\]$/, ""));
    const normalized = segments.map(normalizeModuleFieldName);
    const leaf = normalized[normalized.length - 1] || normalizeModuleFieldName(field.name);
    const compound = normalized.slice(-2).join("");
    if (category === "guns") {
      const shotsIndex = normalized.indexOf("shots");
      if (shotsIndex >= 0 && normalized.length > shotsIndex + 2) {
        const shotField = normalized.slice(shotsIndex + 2).join("");
        const definition = MODULE_FIELD_DEFINITIONS.gunShots[shotField] || MODULE_FIELD_DEFINITIONS.gunShots[leaf];
        if (definition) return Object.assign({}, definition, {context: "Снаряд: " + segments[shotsIndex + 1]});
      }
    }
    const categoryDefinitions = MODULE_FIELD_DEFINITIONS[category] || {};
    const definition = categoryDefinitions[compound] || categoryDefinitions[leaf] ||
      MODULE_FIELD_DEFINITIONS.common[compound] || MODULE_FIELD_DEFINITIONS.common[leaf];
    return definition ? Object.assign({}, definition) : null;
  }

  function moduleFieldFormat(type) {
    return ({
      number: "число",
      integer: "целое число",
      text: "текст",
      boolean: "да / нет",
      vector: "несколько чисел через пробел",
      curve: "кривая (пары значений)"
    })[type] || "";
  }

  function renderModuleFieldControl(category, selectedRecord, field, definition) {
    const path = moduleFieldPath(selectedRecord, field);
    const legacyPath = field.path || "";
    const value = getModuleValue(category, path, field.value == null ? "" : field.value, legacyPath);
    const rawValue = value == null ? "" : String(value);
    const synthetic = field.synthetic === true;
    const attrs = ' data-module-path="' + esc(path) + '" data-module-legacy-path="' +
      esc(legacyPath) + '" data-module-synthetic="' + (synthetic ? "true" : "false") +
      '" aria-label="' + esc(definition.label) + '"';
    if (definition.type === "curve" || definition.type === "vector") {
      return '<textarea rows="' + (definition.type === "curve" ? "3" : "2") + '"' + attrs +
        ' placeholder="' + (synthetic ? "Не задано — можно добавить" : "Значения в исходном формате XML") +
        '">' + esc(rawValue) + '</textarea>';
    }
    if (definition.type === "boolean") {
      const normalizedValue = rawValue.toLowerCase();
      return '<select' + attrs + '><option value="" ' + (!rawValue ? "selected" : "") +
        '>Не задано</option><option value="true" ' +
        (normalizedValue === "true" || normalizedValue === "1" ? "selected" : "") +
        '>Да</option><option value="false" ' +
        (normalizedValue === "false" || normalizedValue === "0" ? "selected" : "") +
        '>Нет</option></select>';
    }
    const inputType = definition.type === "number" || definition.type === "integer" ? "number" : "text";
    const step = definition.step ? ' step="' + esc(definition.step) + '"' : "";
    const min = definition.min != null ? ' min="' + esc(definition.min) + '"' : "";
    const max = definition.max != null ? ' max="' + esc(definition.max) + '"' : "";
    return '<input type="' + inputType + '"' + step + min + max + attrs +
      ' placeholder="' + (synthetic ? "Не задано — можно добавить" : "Не задано") +
      '" value="' + esc(rawValue) + '">';
  }

  function renderModules() {
    renderModuleTree();
    $$(".module-tab").forEach(button => button.classList.toggle("active", button.dataset.module === state.moduleCategory));
    const category = state.moduleCategory;
    const hullMode = category === "hull";
    $("#shared-module-select").disabled = hullMode;
    $("#apply-shared-module").disabled = hullMode;
    $("#convert-to-shared").disabled = hullMode;
    $("#module-add").disabled = hullMode;
    $("#module-delete").disabled = hullMode;
    const records = currentModuleRecords();
    if (!records.length) {
      $("#module-current").textContent = "В архиве отсутствуют записи этой категории.";
      $("#module-field-table").innerHTML = '<div class="empty-state">Нет параметров для этой категории.</div>';
      $("#module-add").disabled = true;
      $("#module-delete").disabled = true;
      renderModuleLinks(null);
    } else {
      const currentSelection = String(((state.editor || {}).moduleSelection || {})[category] || "").toLowerCase();
      const selectedIndex = records.findIndex(record => String(record.id).toLowerCase() === currentSelection);
      if (state.moduleIndex < 0 && selectedIndex >= 0) state.moduleIndex = selectedIndex;
      state.moduleIndex = Math.max(0, Math.min(state.moduleIndex, records.length - 1));
      const options = records.map((record, index) =>
        '<option value="' + index + '" ' + (index === state.moduleIndex ? "selected" : "") + '>' +
        esc(record.name) + " · " + esc(record.id) + '</option>'
      ).join("");
      $("#module-current").innerHTML = '<label class="field"><span>Выбранная запись</span><select id="local-module-record">' +
        options + '</select></label>';
      const selected = records[state.moduleIndex];
      const byPath = new Map();
      (selected.fields || []).forEach(field => {
        const definition = moduleFieldDefinition(category, field);
        if (!definition) return;
        const relative = String(field.xmlPath || field.path || "").replace(/^[^:]+:/, "");
        byPath.set(relative.toLowerCase(), Object.assign({}, field, {definition}));
      });
      const prefix = selected.source === "vehicle" ? "vehicle-xml:" : "component-xml:";
      const legacyPrefix = selected.source === "vehicle" ? "vehicle/" : "component/";
      moduleOptionalFieldSpecs(category, selected).forEach(spec => {
        const key = String(spec.path).toLowerCase();
        if (byPath.has(key)) return;
        byPath.set(key, {
          name: spec.name,
          xmlPath: prefix + spec.path,
          path: legacyPrefix + spec.path,
          value: "",
          synthetic: true,
          definition: spec
        });
      });
      const fields = Array.from(byPath.values()).sort((a,b) =>
        String(a.definition.label).localeCompare(String(b.definition.label), "ru")
      );
      $("#module-field-table").innerHTML = fields.length ? fields.map(field => {
        const definition = field.definition;
        const path = moduleFieldPath(selected, field);
        const value = getModuleValue(category, path, field.value == null ? "" : field.value, field.path || "");
        const assigned = value != null && String(value).trim() !== "";
        const context = definition.context ? " · " + definition.context : "";
        return '<div class="module-field-row ' + (assigned ? "assigned" : "unassigned") + (field.synthetic ? " optional" : "") + '">' +
          '<div class="module-field-copy">' +
          '<strong title="' + esc(field.name || field.xmlPath || "") + '">' + esc(definition.label) + '</strong>' +
          '<small>' + esc(definition.description + context) + ' Формат: ' + esc(moduleFieldFormat(definition.type)) + '.</small>' +
          '<code>' + esc(field.name || "") + '</code></div>' +
          renderModuleFieldControl(category, selected, field, definition) +
          '</div>';
      }).join("") : '<div class="empty-state">В этом модуле нет подтверждённых игровых параметров.</div>';
      $("#module-add").disabled = false;
      $("#module-delete").disabled = false;
      renderModuleLinks(selected);
    }
  }

      function getModuleValue(category, path, original, legacyPath) {
    const map = (state.editor || {}).moduleValues || {};
    const values = map[category] || {};
    if (Object.prototype.hasOwnProperty.call(values, path)) return values[path];
    if (legacyPath && Object.prototype.hasOwnProperty.call(values, legacyPath)) return values[legacyPath];
    return original;
  }



    function collectModuleFields() {
    if (!state.editor) return;
    const category = state.moduleCategory;
    state.editor.moduleValues = state.editor.moduleValues || {};
    state.editor.moduleValues[category] = state.editor.moduleValues[category] || {};
    $$("[data-module-path]").forEach(input => {
      if (input.dataset.moduleSynthetic === "true" && !String(input.value || "").trim()) return;
      state.editor.moduleValues[category][input.dataset.modulePath] = input.value;
    });
  }



  async function loadModuleLibrary() {
    const category = state.moduleCategory;
    if (category === "hull") {
      state.moduleLibrary = [];
      renderModuleLibrary();
      return;
    }
    try {
      state.moduleLibrary = await request("/api/modules?category=" + encodeURIComponent(category));
      renderModuleLibrary();
    } catch (error) {
      $("#shared-module-select").innerHTML = '<option value="">Не удалось загрузить библиотеку</option>';
    }
  }

  function renderModuleLibrary() {
    const options = state.moduleLibrary.map((module, index) =>
      '<option value="' + index + '">' + esc(module.name) + " · " + esc(module.vehicleId) + " [" + esc(module.moduleId) + "]</option>"
    ).join("");
    $("#shared-module-select").innerHTML = '<option value="">Не заменять</option>' + options;
  }

  async function changeModuleCategory(category) {
    collectModuleFields();
    state.moduleCategory = category;
    state.moduleIndex = -1;
    renderModules();
    await loadModuleLibrary();
  }

  async function applySharedModule() {
    if (!state.editor || state.moduleCategory === "hull") return;
    collectModuleFields();
    const index = Number($("#shared-module-select").value);
    const selected = state.moduleLibrary[index];
    if (!selected) {
      toast("Выберите модуль из библиотеки.", "info");
      return;
    }
    const currentRecord = currentModuleRecords()[state.moduleIndex];
    if (currentRecord) {
      state.editor.moduleSelection = state.editor.moduleSelection || {};
      state.editor.moduleSelection[state.moduleCategory] = currentRecord.id;
    }
    state.editor.sharedModules = state.editor.sharedModules || {};
    state.editor.sharedModules[state.moduleCategory] = {
      vehicleId: selected.vehicleId, moduleId: selected.moduleId
    };
    const source = state.validated.find(row => row.id === selected.vehicleId);
    toast("Выбран shared-модуль " + selected.moduleId + ". Параметры будут скопированы при сохранении.", "success");
    if (source) $("#module-current").textContent = "Источник: " + source.id + " · " + selected.name;
    $("#editor-save-state").textContent = "Есть несохранённые изменения";
  }

  function convertCurrentToShared() {
    if (!state.editor || !state.selectedValidated || state.moduleCategory === "hull") return;
    const records = currentModuleRecords();
    const selected = records[state.moduleIndex];
    if (!selected) {
      toast("В этой категории нет модуля.", "info");
      return;
    }
    state.editor.sharedModules = state.editor.sharedModules || {};
    state.editor.sharedModules[state.moduleCategory] = {
      vehicleId: state.selectedValidated, moduleId: selected.id
    };
    $("#editor-save-state").textContent = "Есть несохранённые изменения";
    toast("Модуль отмечен как shared selection для текущей машины.", "success");
  }

  async function saveValidated() {
    if (!state.editor || !state.selectedValidated) {
      toast("Сначала выберите машину.", "info");
      return;
    }
    try {
      collectModuleFields();
      updateEditorFromFields();
      const result = await post("/api/vehicle-res/save", {
        id: state.selectedValidated, editor: state.editor
      });
      state.editor = result.editor;
      $("#editor-save-state").textContent = "Сохранено в VehicleRes/" + state.selectedValidated + ".zip";
      toast("Изменения сохранены.", "success");
      await loadValidatedList();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function extractAllTreeAsValid() {
    try {
      await post("/api/run/tree-extract-valid", {nation: state.selectedNation || "ussr"});
      toast("Запущено: извлечение, конвертация, VehicleRes и назначение ID по строке/колонке.", "success");
      await refreshStatus();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function loadTech() {
    if (state.techDirty && !window.confirm("Есть несохранённые изменения дерева. Обновить и отменить их?")) return;
    state.techDirty = false;
    state.techConnectionSourceId = "";
    try {
      const nation = state.selectedNation || "usa";
      const [result, idGrid] = await Promise.all([
        request("/api/tech?nation=" + encodeURIComponent(nation)),
        request("/api/id-grid?nation=" + encodeURIComponent(nation))
      ]);
      renderNationSelector(result.nations || []);
      state.techRows = result.vehicles || [];
      state.techPoolRows = idGrid.vehicles || [];
      state.techIdSlots = Array.isArray(idGrid.slots) ? idGrid.slots.slice() : Array(256).fill(null);
      state.techNation = nation;
      refreshEffectiveTreeLinks();
      renderTechBoard();
      if (state.techLinkSourceId) loadTechLinkModules();
    } catch (error) {
      toast("Не удалось загрузить дерево наций: " + error.message, "error");
    }
  }

  function renderNationSelector(nations) {
    const available = nations.length ? nations : [
      { id: "usa", name: "США" }, { id: "germany", name: "Германия" },
      { id: "ussr", name: "СССР" }, { id: "china", name: "Китай" },
      { id: "france", name: "Франция" }, { id: "uk", name: "Великобритания" },
      { id: "japan", name: "Япония" }, { id: "czech", name: "Чехословакия" },
      { id: "sweden", name: "Швеция" }, { id: "poland", name: "Польша" },
      { id: "italy", name: "Италия" }
    ];
    if (!available.some(nation => nation.id === state.selectedNation)) state.selectedNation = available[0].id;
    const markup = available.map(nation =>
      '<button class="nation-button ' + (nation.id === state.selectedNation ? "active" : "") + '" data-nation="' + esc(nation.id) + '">' + esc(nation.name) + '</button>'
    ).join("");
    $("#nation-selector").innerHTML = markup;
    $("#id-grid-nation-selector").innerHTML = markup;
  }

  async function selectNation(nation) {
    if (state.techDirty && nation !== state.selectedNation) {
      if (!window.confirm("Есть несохранённые изменения текущей нации. Переключиться без сохранения?")) return;
      state.techDirty = false;
    }
    if (state.idGridDirty && nation !== state.selectedNation) {
      if (!window.confirm("Есть несохранённые назначения ID текущей нации. Переключиться без сохранения?")) return;
      state.idGridDirty = false;
    }
    state.selectedNation = nation;
    state.techConnectionSourceId = "";
    $$(".nation-button").forEach(button => button.classList.toggle("active", button.dataset.nation === nation));
    try {
      const [result, idGrid] = await Promise.all([
        request("/api/tech?nation=" + encodeURIComponent(nation)),
        request("/api/id-grid?nation=" + encodeURIComponent(nation))
      ]);
      state.techRows = result.vehicles || [];
      state.techPoolRows = idGrid.vehicles || [];
      state.techIdSlots = Array.isArray(idGrid.slots) ? idGrid.slots.slice() : Array(256).fill(null);
      refreshEffectiveTreeLinks();
      renderTechBoard();
      if (state.techLinkSourceId) loadTechLinkModules();
      if (state.tab === "ids") await loadIdGrid(nation);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  function renderTechBoard() {
    const rows = state.techRows.filter(row => row.hasIdSlot);
    const maxRow = Math.max(12, ...rows.map(row => Math.max(1, Number(row.gridRow) || 1))) + 1;
    const maxColumn = Math.max(16, ...rows.map(row => Math.max(1, Number(row.gridColumn) || 1))) + 1;
    const grid = $("#tech-grid");
    grid.classList.toggle("mode-delete", state.techMode === "delete");
    grid.classList.toggle("mode-add", state.techMode === "add");
    grid.style.gridTemplateColumns = "42px repeat(" + maxColumn + ", 178px)";
    const modeButton = $("#tech-mode-toggle");
    if (modeButton) {
      modeButton.textContent = state.techMode === "add" ? "Режим: ДОБАВЛЕНИЕ" : "Режим: УДАЛЕНИЕ";
      modeButton.classList.toggle("mode-delete", state.techMode === "delete");
      modeButton.setAttribute("aria-pressed", state.techMode === "delete" ? "true" : "false");
    }
    const statusRank = { missing: 6, orphan: 5, module: 4, assigned: 3, ready: 2, building: 1 };
    const statusClass = status => ({
      missing: "status-missing", orphan: "status-orphan", module: "status-module",
      assigned: "status-assigned", ready: "status-ready", building: "status-assigned"
    })[status] || "status-empty";
    const statusLabel = {
      missing: "ID назначен · архив не найден", orphan: "Нет входящей связи",
      module: "Есть потомок · нет в модульном дереве", assigned: "Назначено",
      ready: "Попадёт в игру", building: "Сборка"
    };
    let markup = '<div class="tech-grid-corner">R / C</div>';
    for (let column = 1; column <= maxColumn; column++) {
      markup += '<div class="tech-grid-column-header">' + column + '</div>';
    }
    for (let rowNumber = 1; rowNumber <= maxRow; rowNumber++) {
      markup += '<div class="tech-grid-row-header">' + rowNumber + '</div>';
      for (let column = 1; column <= maxColumn; column++) {
        const occupants = rows.filter(item =>
          Number(item.gridRow || 1) === rowNumber &&
          Number(item.gridColumn || 1) === column
        );
        const chosenStatus = occupants.length ? occupants.slice().sort((a,b) =>
          (statusRank[b.status] || 0) - (statusRank[a.status] || 0)
        )[0].status : "empty";
        const cards = occupants.map(item => {
          const convertButton = !item.converted && item.extractId
            ? '<button class="tech-convert-button" type="button" data-tech-convert-id="' + esc(item.extractId) + '">Конвертировать</button>'
            : "";
          const technicalId = item.technicalId || item.id;
          const sourceSelected = String(state.techConnectionSourceId).toLowerCase() === String(technicalId).toLowerCase();
          return '<div class="tech-cell-vehicle" data-tech-select-id="' + esc(technicalId) + '" title="' + esc(item.name || technicalId) + '">' +
            '<button class="tech-node-port tech-node-port-in" type="button" data-tech-port="in" data-tech-port-id="' + esc(technicalId) + '" title="Входящие связи" aria-label="Входящие связи для ' + esc(technicalId) + '"></button>' +
            '<strong>' + esc(item.name || "Имя не задано") + '</strong>' +
            '<span>' + esc(technicalId) + '</span>' +
            '<small class="tech-cell-status">' + esc(statusLabel[item.status] || "Назначено") + '</small>' +
            convertButton +
            '<button class="tech-node-port tech-node-port-out ' + (sourceSelected ? "selected" : "") + '" type="button" data-tech-port="out" data-tech-port-id="' + esc(technicalId) + '" title="Исходящие связи" aria-label="Исходящие связи для ' + esc(technicalId) + '"></button>' +
            '</div>';
        }).join("");
        markup += '<div class="tech-grid-cell ' + statusClass(chosenStatus) + ' ' +
          (rowNumber === 1 && column === 1 ? "origin-cell" : "") +
          (occupants.length ? " occupied-cell" : " status-empty") +
          '" data-cell-row="' + rowNumber + '" data-cell-column="' + column + '">' +
          '<span class="tech-cell-coordinates">' + rowNumber + ' : ' + column + '</span>' +
          (cards || '<span class="tech-cell-empty">Пусто</span>') + '</div>';
      }
    }
    grid.innerHTML = markup;
    try {
      drawTechConnectors();
    } catch (error) {
      sendClientLog("Tech tree connector rendering failed: " + error.message, error.stack);
    }
    $("#tech-row-count").textContent = rows.length + " назначено в ID · " +
      rows.filter(row => row.converted).length + " готово · " +
      rows.filter(row => row.validated).length + " попадёт в игру";

    const filter = state.techSearch.trim().toLowerCase();
    const poolRows = state.techPoolRows.filter(row => row.converted &&
      (row.id + " " + row.name + " " + row.technicalId)
        .toLowerCase().includes(filter)
    );
    $("#tech-vehicle-pool").innerHTML = poolRows.length ? poolRows.map(row =>
      '<article class="tech-pool-card" draggable="true" data-tech-card-id="' + esc(row.id) + '">' +
      '<div class="tech-pool-image"><img loading="lazy" src="/api/image?stage=' + encodeURIComponent(row.sourceStage || "converted") + '&id=' + encodeURIComponent(row.id) +
      '" alt="" onerror="this.style.visibility=\'hidden\'"></div>' +
      '<div class="tech-pool-copy"><strong>' + esc(row.name || "Имя не задано") + '</strong>' +
      '<span>' + esc(row.technicalId || row.id) + '</span><small>' + (row.vehicleRes ? "VehicleRes" : "Converted") +
      (row.assigned ? " · Назначено" : " · Не назначено") + '</small></div>' +
      '<span class="tech-drag-grip" aria-hidden="true">⋮⋮</span></article>'
    ).join("") : '<div class="empty-state">Нет архивов Converted или VehicleRes для выбранной нации.</div>';
    $("#save-tech").textContent = state.techDirty ? "Сохранить изменения *" : "Сохранить изменения";
    renderTechModuleUnlockEditor();
  }

  function techRowLabel(row) {
    return (row.name || "Имя не задано") + " · " + (row.technicalId || row.id);
  }

  function refreshEffectiveTreeLinks() {
    const byId = new Map(state.techRows.map(row => [String(row.technicalId || "").toLowerCase(), row]));
    state.techRows.forEach(row => {
      const moduleTargets = Object.values(row.moduleUnlocks || {}).flatMap(items =>
        items && typeof items === "object" ? Object.values(items) : []
      );
      const values = [...(row.treeChildrenXml || []), ...moduleTargets, row.nextVehicleId].filter(Boolean);
      row.treeChildren = Array.from(new Map(values.map(value => [String(value).toLowerCase(), value])).values());
      row.treeParents = [];
    });
    state.techRows.forEach(row => {
      (row.treeChildren || []).forEach(childId => {
        const child = byId.get(String(childId).toLowerCase());
        if (child && !child.treeParents.some(value => String(value).toLowerCase() === String(row.technicalId).toLowerCase())) {
          child.treeParents.push(row.technicalId);
        }
      });
    });
  }

  function renderTechModuleUnlockEditor() {
    const sourceSelect = $("#tech-link-source");
    const categorySelect = $("#tech-link-category");
    const targetSelect = $("#tech-link-target");
    const moduleSelect = $("#tech-link-module");
    if (!sourceSelect || !categorySelect || !targetSelect || !moduleSelect) return;
    const sources = state.techRows.filter(row => row.converted && row.id);
    if (!sources.some(row => String(row.id).toLowerCase() === String(state.techLinkSourceId).toLowerCase())) {
      state.techLinkSourceId = sources[0] ? sources[0].id : "";
    }
    const source = sources.find(row => String(row.id).toLowerCase() === String(state.techLinkSourceId).toLowerCase());
    sourceSelect.innerHTML = sources.map(row =>
      '<option value="' + esc(row.id) + '">' + esc(techRowLabel(row)) + '</option>'
    ).join("") || '<option value="">Нет конвертированных машин</option>';
    sourceSelect.value = state.techLinkSourceId || "";
    const categories = [
      ["chassis","Шасси"],["engines","Двигатель"],["turrets","Башня"],
      ["guns","Орудие"],["radios","Радиостанция"],["fueltanks","Топливный бак"]
    ];
    categorySelect.innerHTML = categories.map(item =>
      '<option value="' + item[0] + '">' + item[1] + '</option>'
    ).join("");
    categorySelect.value = state.techLinkCategory || "guns";
    const targetOptions = state.techRows.filter(row => !source ||
      String(row.technicalId).toLowerCase() !== String(source.technicalId).toLowerCase()
    );
    targetSelect.innerHTML = '<option value="">Не назначена</option>' + targetOptions.map(row =>
      '<option value="' + esc(row.technicalId) + '">' + esc(techRowLabel(row)) + '</option>'
    ).join("");
    if (!targetOptions.some(row => String(row.technicalId).toLowerCase() === String(state.techLinkTargetId).toLowerCase())) {
      state.techLinkTargetId = "";
    }
    targetSelect.value = state.techLinkTargetId || "";
    moduleSelect.innerHTML = '<option value="">Выберите модуль</option>' + (state.techLinkModules || []).map(item =>
      '<option value="' + esc(item.id) + '">' + esc(item.name || item.id) + ' · ' + esc(item.id) + '</option>'
    ).join("");
    $("#tech-link-save").disabled = !source || !state.techLinkModules.length;
    renderTechModuleUnlockList();
  }

  function renderTechModuleUnlockList() {
    const host = $("#tech-link-existing");
    if (!host) return;
    const byTechId = new Map(state.techRows.map(row => [String(row.technicalId || "").toLowerCase(), row]));
    const lines = [];
    state.techRows.forEach(source => {
      Object.entries(source.moduleUnlocks || {}).forEach(([category, modules]) => {
        if (!modules || typeof modules !== "object") return;
        Object.entries(modules).forEach(([moduleId, targetId]) => {
          const target = byTechId.get(String(targetId || "").toLowerCase());
          const targetLabel = target ? (target.name || target.technicalId) : targetId;
          lines.push(
            '<div class="tech-unlock-row"><span><strong>' + esc(source.name || source.technicalId) +
            '</strong><small>' + esc(category) + ' · ' + esc(moduleId) + '</small></span><b>→</b><span>' +
            esc(targetLabel || "Неизвестная техника") + '</span><button type="button" class="button button-quiet button-small" data-remove-tech-unlock="' +
            esc(source.id) + '" data-unlock-category="' + esc(category) + '" data-unlock-module="' + esc(moduleId) +
            '">Убрать</button></div>'
          );
        });
      });
    });
    host.innerHTML = lines.length ? lines.join("") : '<div class="empty-state">Связей «модуль → следующая техника» пока нет.</div>';
  }

  async function loadTechLinkModules() {
    const source = state.techRows.find(row =>
      String(row.id).toLowerCase() === String(state.techLinkSourceId).toLowerCase()
    );
    if (!source) {
      state.techLinkModules = [];
      renderTechModuleUnlockEditor();
      return;
    }
    const stage = source.vehicleRes ? "vehicle-res" : (source.sourceStage || "converted");
    try {
      const detail = await request("/api/detail?stage=" + encodeURIComponent(stage) +
        "&id=" + encodeURIComponent(source.id));
      state.techLinkModules = (detail.components || {})[state.techLinkCategory] || [];
    } catch (error) {
      state.techLinkModules = [];
      toast("Не удалось загрузить список модулей: " + error.message, "error");
    }
    renderTechModuleUnlockEditor();
  }

  async function saveTechModuleUnlock(sourceId, category, moduleId, targetId, remove) {
    const source = state.techRows.find(row => String(row.id).toLowerCase() === String(sourceId).toLowerCase());
    if (!source) return;
    const stage = source.vehicleRes ? "vehicle-res" : (source.sourceStage || "converted");
    try {
      const detail = await request("/api/detail?stage=" + encodeURIComponent(stage) +
        "&id=" + encodeURIComponent(source.id));
      const editor = detail.editor || {};
      editor.moduleUnlocks = editor.moduleUnlocks || {};
      editor.moduleUnlocks[category] = editor.moduleUnlocks[category] || {};
      if (remove) {
        delete editor.moduleUnlocks[category][moduleId];
        if (!Object.keys(editor.moduleUnlocks[category]).length) delete editor.moduleUnlocks[category];
      } else {
        editor.moduleUnlocks[category][moduleId] = targetId;
      }
      await post("/api/vehicle-res/save", {id: source.id, editor});
      toast(remove ? "Связь модуля удалена." : "Связь модуля с техникой сохранена.", "success");
      await loadTech();
    } catch (error) {
      toast("Не удалось сохранить связь модуля: " + error.message, "error");
    }
  }

  function drawTechConnectors() {
    const grid = $("#tech-grid");
    const old = grid.querySelector(".tech-connectors");
    if (old) old.remove();
    const gridRect = grid.getBoundingClientRect();
    const width = Math.max(grid.scrollWidth, gridRect.width);
    const height = Math.max(grid.scrollHeight, gridRect.height);
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "tech-connectors");
    svg.setAttribute("width", String(width));
    svg.setAttribute("height", String(height));
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    const defs = document.createElementNS("http://www.w3.org/2000/svg", "defs");
    const marker = document.createElementNS("http://www.w3.org/2000/svg", "marker");
    marker.setAttribute("id", "tech-arrowhead");
    marker.setAttribute("markerWidth", "7");
    marker.setAttribute("markerHeight", "7");
    marker.setAttribute("refX", "5");
    marker.setAttribute("refY", "3");
    marker.setAttribute("orient", "auto");
    const tip = document.createElementNS("http://www.w3.org/2000/svg", "path");
    tip.setAttribute("d", "M0,0 L6,3 L0,6 Z");
    tip.setAttribute("fill", "#c69a55");
    marker.appendChild(tip);
    defs.appendChild(marker);
    svg.appendChild(defs);

    const visibleRows = rowsForTreeConnectors();
    const byId = new Map(visibleRows.map(row => [String(row.technicalId || "").toLowerCase(), row]));
    const getPort = (technicalId, side) => Array.from(
      grid.querySelectorAll('[data-tech-port="' + side + '"]')
    ).find(port => String(port.dataset.techPortId).toLowerCase() === String(technicalId).toLowerCase());

    visibleRows.forEach(source => {
      (source.treeChildren || []).forEach(childId => {
        const target = byId.get(String(childId).toLowerCase());
        if (!target) return;
        const sourcePort = getPort(source.technicalId, "out");
        const targetPort = getPort(target.technicalId, "in");
        if (!sourcePort || !targetPort) return;
        const a = sourcePort.getBoundingClientRect();
        const b = targetPort.getBoundingClientRect();
        const x1 = a.left + a.width / 2 - gridRect.left;
        const y1 = a.top + a.height / 2 - gridRect.top;
        const x2 = b.left + b.width / 2 - gridRect.left;
        const y2 = b.top + b.height / 2 - gridRect.top;
        const bend = Math.max(24, Math.abs(x2 - x1) * .35);
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", "M " + x1 + " " + y1 + " C " + (x1 + bend) + " " + y1 + ", " + (x2 - bend) + " " + y2 + ", " + x2 + " " + y2);
        path.setAttribute("marker-end", "url(#tech-arrowhead)");
        if (!source.validated || !target.validated) path.setAttribute("class", "connector-muted");
        svg.appendChild(path);
      });
    });
    grid.appendChild(svg);
  }

  function rowsForTreeConnectors() {
    return state.techRows.filter(row => row.technicalId && row.hasIdSlot);
  }

  function addTechTreeConnection(sourceId, targetId) {
    const source = state.techRows.find(row => String(row.technicalId).toLowerCase() === String(sourceId).toLowerCase());
    const target = state.techRows.find(row => String(row.technicalId).toLowerCase() === String(targetId).toLowerCase());
    state.techConnectionSourceId = "";
    if (!source || !target || source === target) {
      renderTechBoard();
      return;
    }
    source.treeChildrenXml = source.treeChildrenXml || [];
    if (source.treeChildrenXml.some(value => String(value).toLowerCase() === String(target.technicalId).toLowerCase())) {
      toast("Такая связь уже существует.", "info");
      renderTechBoard();
      return;
    }
    source.treeChildrenXml.push(target.technicalId);
    state.techDirty = true;
    refreshEffectiveTreeLinks();
    renderTechBoard();
    toast("Связь создана: " + source.technicalId + " → " + target.technicalId, "success");
  }

  async function removeTechPortConnections(technicalId, side) {
    const key = String(technicalId || "").toLowerCase();
    if (!key) return false;
    const affectedUnlocks = state.techRows.filter(row => {
      const targets = Object.values(row.moduleUnlocks || {}).flatMap(items =>
        items && typeof items === "object" ? Object.values(items) : []
      );
      return side === "out"
        ? String(row.technicalId || "").toLowerCase() === key && targets.length > 0
        : targets.some(value => String(value).toLowerCase() === key);
    });
    for (const row of affectedUnlocks) {
      const stage = row.vehicleRes ? "vehicle-res" : (row.sourceStage || "converted");
      try {
        const detail = await request("/api/detail?stage=" + encodeURIComponent(stage) + "&id=" + encodeURIComponent(row.id));
        const editor = detail.editor || {};
        const unlocks = editor.moduleUnlocks || {};
        let changed = false;
        if (side === "out") {
          changed = Object.keys(unlocks).length > 0;
          delete editor.moduleUnlocks;
        } else {
          Object.keys(unlocks).forEach(category => {
            const modules = unlocks[category];
            if (!modules || typeof modules !== "object") return;
            Object.keys(modules).forEach(moduleId => {
              if (String(modules[moduleId]).toLowerCase() === key) {
                delete modules[moduleId];
                changed = true;
              }
            });
            if (!Object.keys(modules).length) delete unlocks[category];
          });
          if (Object.keys(unlocks).length) editor.moduleUnlocks = unlocks;
          else delete editor.moduleUnlocks;
        }
        if (changed) {
          await post("/api/vehicle-res/save", { id: row.id, editor });
          row.moduleUnlocks = editor.moduleUnlocks || {};
        }
      } catch (error) {
        toast("Не удалось удалить связи прогрессии модулей: " + error.message, "error");
        return false;
      }
    }

    state.techRows.forEach(row => {
      const rowKey = String(row.technicalId || "").toLowerCase();
      if (side === "out" && rowKey === key) {
        row.treeChildrenXml = [];
        if (row.nextVehicleId) {
          row.nextVehicleId = "";
          row.nextVehicleDirty = true;
        }
      } else if (side === "in") {
        row.treeChildrenXml = (row.treeChildrenXml || []).filter(value => String(value).toLowerCase() !== key);
        if (String(row.nextVehicleId || "").toLowerCase() === key) {
          row.nextVehicleId = "";
          row.nextVehicleDirty = true;
        }
      }
    });
    refreshEffectiveTreeLinks();
    state.techDirty = true;
    state.techConnectionSourceId = "";
    renderTechBoard();
    toast(side === "out" ? "Все исходящие связи удалены." : "Все входящие связи удалены.", "success");
    return true;
  }

  async function removeTechAssignedNode(technicalId) {
    if (state.techDirty && !(await saveTech())) return;
    const row = state.techRows.find(item => String(item.technicalId || "").toLowerCase() === String(technicalId).toLowerCase());
    const archiveId = row && (row.archiveId || row.id);
    if (!archiveId) {
      toast("У узла нет ID архива для снятия назначения.", "error");
      return;
    }
    try {
      if (!(await removeTechPortConnections(technicalId, "out"))) return;
      if (!(await removeTechPortConnections(technicalId, "in"))) return;
      if (state.techDirty && !(await saveTech())) return;
      const grid = await request("/api/id-grid?nation=" + encodeURIComponent(state.selectedNation));
      const slots = (grid.slots || Array(256).fill(null)).slice();
      const index = slots.findIndex(value => String(value || "").toLowerCase() === String(archiveId).toLowerCase());
      if (index < 0) {
        toast("Машина уже не назначена в таблице ID.", "info");
        await loadTech();
        return;
      }
      slots[index] = null;
      await post("/api/id-grid/save", { nation: state.selectedNation, slots });
      await loadTech();
      toast("Машина снята с назначения в таблице ID.", "success");
    } catch (error) {
      toast("Не удалось удалить узел: " + error.message, "error");
    }
  }

  async function deleteTechPoolCard(archiveId) {
    const row = state.techPoolRows.find(item => String(item.id).toLowerCase() === String(archiveId).toLowerCase());
    if (!row || !window.confirm("Удалить " + archiveId + " из Converted и VehicleRes? Архивы будут удалены с диска.")) return;
    if (state.techDirty && !(await saveTech())) return;
    try {
      const grid = await request("/api/id-grid?nation=" + encodeURIComponent(state.selectedNation));
      const slots = (grid.slots || Array(256).fill(null)).map(value =>
        String(value || "").toLowerCase() === String(archiveId).toLowerCase() ? null : value
      );
      await post("/api/id-grid/save", { nation: state.selectedNation, slots });
      let deleted = 0;
      for (const stage of ["vehicle-res", "converted"]) {
        try {
          await post("/api/vehicle/delete", { stage, id: archiveId });
          deleted++;
        } catch (error) {
          if (!String(error.message).toLowerCase().includes("не найден")) throw error;
        }
      }
      if (!deleted) throw new Error("Архив не найден ни в Converted, ни в VehicleRes.");
      await loadTech();
      toast("Карточка и назначение машины удалены.", "success");
    } catch (error) {
      toast("Не удалось удалить карточку: " + error.message, "error");
    }
  }

  async function placeTechPoolVehicle(archiveId, nextRow, nextColumn) {
    if (state.techMode !== "add") return;
    const poolVehicle = state.techPoolRows.find(item => String(item.id).toLowerCase() === String(archiveId).toLowerCase());
    if (!poolVehicle) return;
    const technicalId = String(poolVehicle.technicalId || poolVehicle.id);
    let vehicle = state.techRows.find(item =>
      String(item.technicalId || "").toLowerCase() === technicalId.toLowerCase() ||
      String(item.archiveId || item.id || "").toLowerCase() === String(poolVehicle.id).toLowerCase()
    );
    const previousRow = vehicle ? Math.max(1, Number(vehicle.gridRow) || 1) : Math.max(1, Number(poolVehicle.gridRow) || 1);
    const previousColumn = vehicle ? Math.max(1, Number(vehicle.gridColumn) || 1) : Math.max(1, Number(poolVehicle.gridColumn) || 1);
    try {
      if (!poolVehicle.assigned) {
        const slots = state.techIdSlots.slice();
        const freeIndex = slots.findIndex(value => !value);
        if (freeIndex < 0) {
          toast("В таблице ID нет свободных ячеек.", "error");
          return;
        }
        slots[freeIndex] = poolVehicle.id;
        await post("/api/id-grid/save", { nation: state.selectedNation, slots });
        state.techIdSlots = slots;
        poolVehicle.assigned = true;
      }
      if (!vehicle) {
        vehicle = {
          id: poolVehicle.id, archiveId: poolVehicle.id, technicalId,
          name: poolVehicle.name || technicalId, nation: state.selectedNation,
          gridRow: previousRow, gridColumn: previousColumn,
          treeChildrenXml: [], treeChildren: [], treeParents: [], treeParentsXml: [],
          moduleUnlocks: {}, converted: true, validated: true, hasIdSlot: true,
          vehicleRes: !!poolVehicle.vehicleRes, sourceStage: poolVehicle.sourceStage || "converted",
          status: "ready"
        };
        state.techRows.push(vehicle);
      } else {
        vehicle.hasIdSlot = true;
        vehicle.validated = true;
        vehicle.converted = true;
        vehicle.status = "ready";
        vehicle.archiveId = vehicle.archiveId || poolVehicle.id;
      }
      state.techRows.forEach(item => {
        if (item === vehicle || !item.hasIdSlot) return;
        if (Number(item.gridRow || 1) === nextRow && Number(item.gridColumn || 1) === nextColumn) {
          item.gridRow = previousRow;
          item.gridColumn = previousColumn;
          item.treeCoordinatesDirty = true;
        }
      });
      vehicle.gridRow = nextRow;
      vehicle.gridColumn = nextColumn;
      vehicle.treeCoordinatesDirty = true;
      state.techDirty = true;
      renderTechBoard();
    } catch (error) {
      toast("Не удалось добавить машину в дерево: " + error.message, "error");
    }
  }

  async function loadIdGrid(nation = state.selectedNation) {
    if (!$("#id-grid-nation-selector").innerHTML.trim()) {
      renderNationSelector([]);
    }
    if (state.idGridDirty && nation === state.selectedNation &&
        !window.confirm("Есть несохранённые назначения ID. Перезагрузить таблицу и отменить изменения?")) return;
    try {
      const result = await request("/api/id-grid?nation=" + encodeURIComponent(nation));
      state.idSlots = Array.isArray(result.slots) && result.slots.length === 256
        ? result.slots.slice() : Array(256).fill(null);
      state.idVehicles = result.vehicles || [];
      state.idGridDirty = false;
      $("#id-grid-save-state").textContent = "Изменения не сохранены";
      renderIdGrid();
    } catch (error) {
      toast("Не удалось загрузить таблицу ID: " + error.message, "error");
    }
  }

  function renderIdGrid() {
    const grid = $("#id-grid");
    const byId = new Map(state.idVehicles.map(row => [String(row.id).toLowerCase(), row]));
    const assigned = new Set(state.idSlots.filter(Boolean).map(value => String(value).toLowerCase()));
    const statuses = [];
    let count = 0;
    grid.innerHTML = state.idSlots.map((archiveId, index) => {
      const vehicle = archiveId ? byId.get(String(archiveId).toLowerCase()) : null;
      let status = "empty";
      if (archiveId) {
        count++;
        if (!vehicle) status = "missing";
        else if (vehicle.orphan) status = "orphan";
        else status = "ready";
      }
      statuses.push(status);
      const sourceLabel = vehicle && vehicle.vehicleRes ? "VehicleRes" : "Converted";
      return '<div class="id-grid-cell status-' + status + '" data-id-slot="' + index + '" ' +
        (archiveId ? 'draggable="true" data-id-grid-vehicle-id="' + esc(archiveId) + '"' : "") + '>' +
        '<span class="id-slot-number">' + index + '</span>' +
        (vehicle ? '<strong>' + esc(vehicle.name || vehicle.technicalId || vehicle.id) + '</strong><small>' + esc(vehicle.technicalId || vehicle.id) + '</small><small>' + sourceLabel + '</small>' :
          archiveId ? '<strong>' + esc(archiveId) + '</strong><small>Нет в Converted / VehicleRes</small>' :
          '<span class="id-slot-state">—</span>') +
        (archiveId ? '<button class="id-grid-clear" type="button" title="Убрать из списка игры" data-clear-id-slot="' + index + '">×</button>' : "") +
        (vehicle ? '<span class="id-slot-state">Попадёт в игру</span>' : "") +
        '</div>';
    }).join("");
    $("#id-grid-count").textContent = count + " / 256 назначено";
    $("#id-grid-save-state").textContent = state.idGridDirty ? "Есть несохранённые изменения *" : "Изменения не сохранены";
    const filter = ($("#id-grid-search").value || "").trim().toLowerCase();
    const poolRows = state.idVehicles.filter(row =>
      (row.id + " " + row.name + " " + row.technicalId).toLowerCase().includes(filter)
    );
    $("#id-grid-pool").innerHTML = poolRows.length ? poolRows.map(row => {
      const ready = assigned.has(String(row.id).toLowerCase());
      const sourceStage = row.sourceStage || "converted";
      const sourceLabel = row.vehicleRes ? "VehicleRes" : "Converted";
      return '<article class="tech-pool-card" draggable="true" data-id-grid-pool-id="' + esc(row.id) + '">' +
        '<div class="tech-pool-image"><img loading="lazy" src="/api/image?stage=' + encodeURIComponent(sourceStage) + '&id=' + encodeURIComponent(row.id) +
        '" alt="" onerror="this.style.visibility=\'hidden\'"></div>' +
        '<div class="tech-pool-copy"><strong>' + esc(row.name || "Имя не задано") + '</strong><span>' +
        esc(row.technicalId || row.id) + '</span><small>' + esc(row.id) + ' · ' + sourceLabel + '</small></div>' +
        '<span class="id-grid-pool-state ' + (ready ? "ready" : "building") + '">' + (ready ? "В игре" : sourceLabel) + '</span></article>';
    }).join("") : '<div class="empty-state">В Converted нет машин этой нации.</div>';
  }

  function moveIdGridVehicle(vehicleId, slotIndex) {
    const previousIndex = state.idSlots.findIndex(value => String(value || "").toLowerCase() === String(vehicleId).toLowerCase());
    const targetId = state.idSlots[slotIndex];
    if (targetId && String(targetId).toLowerCase() !== String(vehicleId).toLowerCase() && previousIndex < 0) {
      toast("Ячейка занята. Перетащите назначенную машину, чтобы поменять их местами.", "info");
      return;
    }
    if (previousIndex >= 0 && previousIndex !== slotIndex) state.idSlots[previousIndex] = targetId || null;
    state.idSlots[slotIndex] = vehicleId;
    state.idGridDirty = true;
    renderIdGrid();
  }

  async function addTreeToIdGrid() {
    if (!window.confirm(
      "Таблица ID выбранной нации будет полностью заменена списком машин текущего дерева. " +
      "Продолжить?"
    )) return;
    try {
      if (state.techDirty) {
        const saved = await saveTech();
        if (!saved) return;
      }
      const result = await post("/api/id-grid/add-tree", {
        nation: state.selectedNation || "usa"
      });
      toast(
        "В таблицу ID записано " + Number(result.addedCount || 0) +
        " машин. Предыдущие назначения этой нации заменены.",
        "success"
      );
      state.idGridDirty = false;
      await loadTech();
      await loadIdGrid(state.selectedNation);
    } catch (error) {
      toast("Не удалось записать дерево в таблицу ID: " + error.message, "error");
    }
  }

  async function saveIdGrid() {
    try {
      await post("/api/id-grid/save", { nation: state.selectedNation, slots: state.idSlots });
      state.idGridDirty = false;
      $("#id-grid-save-state").textContent = "Сохранено";
      toast("Таблица ID для нации сохранена.", "success");
      await loadIdGrid(state.selectedNation);
    } catch (error) {
      toast("Не удалось сохранить таблицу ID: " + error.message, "error");
    }
  }

  async function convertTechVehicle(archiveId) {
    try {
      await post("/api/run/convert", { ids: [archiveId] });
      state.pendingConvertIds = [archiveId];
      toast("Конвертация запущена для " + archiveId + ".", "success");
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function saveTech() {
    const changedRows = state.techRows.filter(vehicle =>
      vehicle.converted && (vehicle.treeCoordinatesDirty || vehicle.nextVehicleDirty)
    );
    if (!state.techDirty && !changedRows.length) {
      return true;
    }
    let saved = 0;
    try {
      for (const vehicle of changedRows) {
        const editor = {
          technicalId: vehicle.technicalId,
          tier: vehicle.tier,
          purchasePrice: vehicle.purchasePrice,
          researchExperience: vehicle.researchExperience,
          nextVehicleId: vehicle.nextVehicleId || "",
          gridRow: Math.max(1, Number(vehicle.gridRow) || 1),
          gridColumn: Math.max(1, Number(vehicle.gridColumn) || 1),
          treeCoordinatesSet: true,
          nation: vehicle.nation
        };
        await post("/api/vehicle-res/save", {id: vehicle.id, editor});
        saved++;
      }
      const nodes = state.techRows.map(vehicle => ({
        technicalId: vehicle.technicalId,
        gridRow: Math.max(1, Number(vehicle.gridRow) || 1),
        gridColumn: Math.max(1, Number(vehicle.gridColumn) || 1),
        treeChildren: (vehicle.treeChildrenXml || []).slice()
      }));
      const treeResult = await post("/api/tech/save", {
        nation: state.techNation || state.selectedNation,
        nodes
      });
      state.techDirty = false;
      state.techRows.forEach(row => {
        row.treeCoordinatesDirty = false;
        row.nextVehicleDirty = false;
      });
      toast("Дерево сохранено в modified: " + treeResult.nodes + " узлов, " +
        treeResult.edges + " связей. Архивов обновлено: " + saved, "success");
      await loadTech();
      return true;
    } catch (error) {
      toast("Сохранено архивов: " + saved + ". Ошибка сохранения дерева: " + error.message, "error");
      return false;
    }
  }

  async function loadPacking() {
    try {
      const status = await request("/api/status");
      const running = !!(status.job && status.job.running);
      $("#run-pack").disabled = running;
      $("#run-pack-xml").disabled = running;
      $("#run-pack").textContent = running && status.job.name === "pack"
        ? "ПОЛНАЯ УПАКОВКА…" : "▣ ПОЛНАЯ УПАКОВКА";
      $("#run-pack-xml").textContent = running && status.job.name === "pack-xml"
        ? "ОБНОВЛЕНИЕ XML…" : "↻ ТОЛЬКО XML";
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function runPack() {
    if (!window.confirm(
      "Упаковать только машины, назначенные в таблицах ID 0–255? " +
      "Национальные list.xml будут собраны из этих назначений. " +
      "Содержимое целевой папки res_mods будет полностью заменено."
    )) return;
    try {
      await post("/api/run/pack", {});
      toast("Упаковка запущена.", "success");
      await refreshStatus();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function runPackXml() {
    if (!window.confirm(
      "Обновить XML-файлы техники, национальные list.xml и каталоги компонентов? " +
      "Установленные модели и все остальные бинарные ресурсы останутся без изменений."
    )) return;
    try {
      await post("/api/run/pack", { mode: "xml-only" });
      toast("Упаковка XML запущена. Модели останутся без изменений.", "success");
      await refreshStatus();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function openSettings() {
    try {
      const settings = await request("/api/settings");
      setInput("setting-ru", settings.ru_client);
      setInput("setting-eu", settings.eu_client);
      setInput("setting-legacy", settings.legacy_client);
      setInput("setting-priority", settings.priority || "RU");
      $("#settings-modal").hidden = false;
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function saveSettings() {
    try {
      await post("/api/settings", {
        ru_client: $("#setting-ru").value,
        eu_client: $("#setting-eu").value,
        legacy_client: $("#setting-legacy").value,
        priority: $("#setting-priority").value
      });
      $("#settings-modal").hidden = true;
      toast("Настройки сохранены.", "success");
      await refreshStatus();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  function bindEvents() {
    $$(".tab").forEach(button => button.addEventListener("click", () => setTab(button.dataset.tab)));
    $("#run-extract").addEventListener("click", startExtract);
    $("#run-convert").addEventListener("click", runConvert);
    $("#source-search").addEventListener("input", renderIds);
    $("#source-list").addEventListener("click", event => {
      const remove = event.target.closest("[data-delete-stage]");
      if (remove) {
        openDeleteModal(remove.dataset.deleteStage, remove.dataset.deleteId);
        return;
      }
      const check = event.target.closest("[data-convert-id]");
      if (check) return;
      const row = event.target.closest("[data-source-id]");
      if (row) selectSource(row.dataset.sourceId);
    });
    $("#source-list").addEventListener("change", event => {
      const input = event.target.closest("[data-convert-id]");
      if (!input) return;
      if (input.checked) state.marked.add(input.dataset.convertId);
      else state.marked.delete(input.dataset.convertId);
      renderIds();
      if (state.selectedSource === input.dataset.convertId) $("#source-convert-flag").checked = input.checked;
    });
    $("#source-convert-flag").addEventListener("change", event => {
      const id = state.selectedSource;
      if (!id) return;
      if (event.target.checked) state.marked.add(id);
      else state.marked.delete(id);
      renderIds();
    });
    $("#select-unconverted").addEventListener("click", () => {
      state.ids.forEach(row => {
        if (row.extracted) state.marked.add(row.id);
      });
      renderIds();
      if (state.selectedSource) $("#source-convert-flag").checked = state.marked.has(state.selectedSource);
    });

    $("#refresh-converted").addEventListener("click", loadConverted);
    $("#converted-search").addEventListener("input", renderConverted);
    $("#converted-grid").addEventListener("click", event => {
      const remove = event.target.closest("[data-delete-stage]");
      if (remove) {
        openDeleteModal(remove.dataset.deleteStage, remove.dataset.deleteId);
        return;
      }
      const button = event.target.closest("[data-copy-id]");
      if (button) copyToValidated(button.dataset.copyId, false);
    });

    $("#validated-search").addEventListener("input", renderValidatedList);
    $("#validated-registry-body").addEventListener("click", event => {
      if (event.target.closest("input, textarea, select")) return;
      const row = event.target.closest("[data-registry-id]");
      if (row) loadValidatedVehicle(row.dataset.registryId);
    });
    $("#save-validated-table").addEventListener("click", saveValidatedTable);
    $("#validated-list").addEventListener("click", event => {
      const remove = event.target.closest("[data-delete-stage]");
      if (remove) {
        openDeleteModal(remove.dataset.deleteStage, remove.dataset.deleteId);
        return;
      }
      const row = event.target.closest("[data-validated-id]");
      if (row) loadValidatedVehicle(row.dataset.validatedId);
    });
    $("#module-tabs").addEventListener("click", event => {
      const button = event.target.closest("[data-module]");
      if (button) changeModuleCategory(button.dataset.module);
    });
    $("#module-tree-grid").addEventListener("click", event => {
      const button = event.target.closest("[data-tree-module]");
      if (!button) return;
      collectModuleFields();
      state.moduleCategory = button.dataset.treeModule;
      state.moduleIndex = Number(button.dataset.treeIndex || 0);
      renderModules();
      loadModuleLibrary();
    });
    $("#module-current").addEventListener("change", event => {
      if (event.target.id === "local-module-record") {
        collectModuleFields();
        state.moduleIndex = Number(event.target.value || 0);
        renderModules();
      }
    });
    $("#module-field-table").addEventListener("input", event => {
      const input = event.target.closest("[data-module-path]");
      if (!input) return;
      collectModuleFields();
      const row = input.closest(".module-field-row");
      if (row) {
        const assigned = input.value.trim() !== "";
        row.classList.toggle("assigned", assigned);
        row.classList.toggle("unassigned", !assigned);
      }
      $("#editor-save-state").textContent = "Есть несохранённые изменения";
    });
    $("#module-links-panel").addEventListener("change", event => {
      const select = event.target.closest("[data-module-child-category]");
      if (select && state.editor) {
        const category = state.moduleCategory;
        const parentId = select.dataset.moduleParentId;
        const childCategory = select.dataset.moduleChildCategory;
        state.editor.moduleLinks = state.editor.moduleLinks || {};
        state.editor.moduleLinks[category] = state.editor.moduleLinks[category] || {};
        state.editor.moduleLinks[category][parentId] = state.editor.moduleLinks[category][parentId] || {};
        state.editor.moduleLinks[category][parentId][childCategory] =
          Array.from(select.selectedOptions).map(option => option.value);
        $("#editor-save-state").textContent = "Есть несохранённые изменения";
      }
      const unlock = event.target.closest("#module-unlock-select");
      if (unlock && state.editor) {
        const category = state.moduleCategory;
        const parentId = unlock.dataset.moduleParentId;
        state.editor.moduleUnlocks = state.editor.moduleUnlocks || {};
        state.editor.moduleUnlocks[category] = state.editor.moduleUnlocks[category] || {};
        if (unlock.value) state.editor.moduleUnlocks[category][parentId] = unlock.value;
        else delete state.editor.moduleUnlocks[category][parentId];
        $("#editor-save-state").textContent = "Есть несохранённые изменения";
      }
    });
    $("#module-add").addEventListener("click", async () => {
      const record = currentModuleRecords()[state.moduleIndex];
      if (!record || state.moduleCategory === "hull" || !state.selectedValidated) return;
      const suggested = (String(record.id).slice(0, 88) + "_Copy");
      const newModuleId = window.prompt("ID новой записи модуля:", suggested);
      if (!newModuleId) return;
      try {
        collectModuleFields();
        updateEditorFromFields();
        const saved = await post("/api/vehicle-res/save", {
          id: state.selectedValidated, editor: state.editor
        });
        state.editor = saved.editor || state.editor;
        const result = await post("/api/module/edit", {
          id: state.selectedValidated, category: state.moduleCategory,
          moduleId: record.id, action: "add", newModuleId: newModuleId.trim()
        });
        await loadValidatedVehicle(state.selectedValidated, state.moduleCategory, result.moduleId);
        toast("Создан модуль " + result.moduleId + ".", "success");
      } catch (error) {
        toast(error.message, "error");
      }
    });
    $("#module-delete").addEventListener("click", async () => {
      const record = currentModuleRecords()[state.moduleIndex];
      if (!record || state.moduleCategory === "hull" || !state.selectedValidated) return;
      if (!window.confirm("Удалить модуль " + record.id + " и убрать ссылки на него?")) return;
      try {
        collectModuleFields();
        updateEditorFromFields();
        const saved = await post("/api/vehicle-res/save", {
          id: state.selectedValidated, editor: state.editor
        });
        state.editor = saved.editor || state.editor;
        await post("/api/module/edit", {
          id: state.selectedValidated, category: state.moduleCategory,
          moduleId: record.id, action: "delete"
        });
        await loadValidatedVehicle(state.selectedValidated, state.moduleCategory);
        toast("Модуль " + record.id + " удалён.", "success");
      } catch (error) {
        toast(error.message, "error");
      }
    });
    $("#shared-module-select").addEventListener("focus", loadModuleLibrary);
    $("#apply-shared-module").addEventListener("click", applySharedModule);
    $("#convert-to-shared").addEventListener("click", convertCurrentToShared);
    ["field-technical-id", "field-name", "field-short-name", "field-description", "field-role",
      "field-tier", "field-nation", "field-currency", "field-price-credits", "field-price-gold",
      "field-price-crystal", "field-xp", "field-next", "gun-min", "gun-max", "gun-curve"].forEach(id => {
      $("#" + id).addEventListener("input", () => {
        if ($("#editor-save-state")) $("#editor-save-state").textContent = "Есть несохранённые изменения";
      });
    });
    $("#field-tier").addEventListener("change", applyTierPriceDefaults);
    $("#field-currency").addEventListener("change", () => {
      if (!state.editor) return;
      state.editor.purchaseCurrency = $("#field-currency").value || "experience";
      const prices = state.editor.prices || defaultPricesForTier(state.editor.tier);
      state.editor.purchasePrice = Number(state.editor.purchaseCurrency === "experience" ? $("#field-xp").value : prices[state.editor.purchaseCurrency] || 0);
      $("#editor-save-state").textContent = "Есть несохранённые изменения";
    });
    $("#save-vehicle").addEventListener("click", saveValidated);
    $("#save-vehicle-bottom").addEventListener("click", saveValidated);
    $("#refresh-tech").addEventListener("click", loadTech);
    $("#nation-selector").addEventListener("click", event => {
      const button = event.target.closest("[data-nation]");
      if (button) selectNation(button.dataset.nation);
    });
    $("#id-grid-nation-selector").addEventListener("click", event => {
      const button = event.target.closest("[data-nation]");
      if (button) selectNation(button.dataset.nation);
    });
    $("#tech-card-search").addEventListener("input", event => {
      state.techSearch = event.target.value || "";
      renderTechBoard();
    });
    $("#extract-tree-valid").addEventListener("click", extractAllTreeAsValid);
    $("#tech-link-source").addEventListener("change", event => {
      state.techLinkSourceId = event.target.value || "";
      state.techLinkModules = [];
      renderTechModuleUnlockEditor();
      loadTechLinkModules();
    });
    $("#tech-link-category").addEventListener("change", event => {
      state.techLinkCategory = event.target.value || "guns";
      state.techLinkModules = [];
      renderTechModuleUnlockEditor();
      loadTechLinkModules();
    });
    $("#tech-link-target").addEventListener("change", event => {
      state.techLinkTargetId = event.target.value || "";
    });
    $("#tech-link-save").addEventListener("click", () => {
      const sourceId = $("#tech-link-source").value;
      const category = $("#tech-link-category").value;
      const moduleId = $("#tech-link-module").value;
      const targetId = $("#tech-link-target").value;
      if (!sourceId || !category || !moduleId || !targetId) {
        toast("Выберите исходную машину, модуль и открываемую технику.", "info");
        return;
      }
      saveTechModuleUnlock(sourceId, category, moduleId, targetId, false);
    });
    $("#tech-link-existing").addEventListener("click", event => {
      const button = event.target.closest("[data-remove-tech-unlock]");
      if (!button) return;
      saveTechModuleUnlock(
        button.dataset.removeTechUnlock,
        button.dataset.unlockCategory,
        button.dataset.unlockModule,
        "",
        true
      );
    });
    $("#tech-vehicle-pool").addEventListener("dragstart", event => {
      const card = event.target.closest("[data-tech-card-id]");
      if (!card || !event.dataTransfer || state.techMode !== "add") {
        if (event.dataTransfer) event.dataTransfer.effectAllowed = "none";
        return;
      }
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", card.dataset.techCardId);
    });
    $("#tech-vehicle-pool").addEventListener("click", event => {
      const card = event.target.closest("[data-tech-card-id]");
      if (card && state.techMode === "delete") deleteTechPoolCard(card.dataset.techCardId);
    });
    $("#tech-mode-toggle").addEventListener("click", () => {
      state.techMode = state.techMode === "add" ? "delete" : "add";
      state.techConnectionSourceId = "";
      state.techPointerStartId = "";
      renderTechBoard();
    });
    $("#tech-grid").addEventListener("pointerdown", event => {
      const port = event.target.closest('[data-tech-port="out"]');
      if (!port || state.techMode !== "add") return;
      state.techPointerStartId = port.dataset.techPortId || "";
    });
    $("#tech-grid").addEventListener("pointerup", event => {
      if (!state.techPointerStartId) return;
      const sourceId = state.techPointerStartId;
      state.techPointerStartId = "";
      const target = event.target.closest('[data-tech-port="in"]');
      if (target && state.techMode === "add") {
        addTechTreeConnection(sourceId, target.dataset.techPortId || "");
      }
    });
    $("#tech-grid").addEventListener("pointercancel", () => {
      state.techPointerStartId = "";
    });
    $("#tech-grid").addEventListener("click", event => {
      const port = event.target.closest("[data-tech-port]");
      if (port) {
        event.preventDefault();
        event.stopPropagation();
        const id = port.dataset.techPortId || "";
        if (state.techMode === "delete") {
          removeTechPortConnections(id, port.dataset.techPort);
        } else if (port.dataset.techPort === "out") {
          state.techConnectionSourceId = id;
          renderTechBoard();
        } else if (state.techConnectionSourceId) {
          addTechTreeConnection(state.techConnectionSourceId, id);
        } else {
          toast("Сначала нажмите выходную точку справа на исходной машине.", "info");
        }
        return;
      }
      const convert = event.target.closest("[data-tech-convert-id]");
      if (convert) {
        if (state.techMode === "delete") {
          const node = convert.closest("[data-tech-select-id]");
          if (node) removeTechAssignedNode(node.dataset.techSelectId);
        } else {
          convertTechVehicle(convert.dataset.techConvertId);
        }
        return;
      }
      const node = event.target.closest("[data-tech-select-id]");
      if (node && state.techMode === "delete") {
        removeTechAssignedNode(node.dataset.techSelectId);
      }
    });
    $("#tech-grid").addEventListener("dragover", event => {
      const cell = event.target.closest("[data-cell-row]");
      if (!cell) return;
      event.preventDefault();
      cell.classList.add("drop-target");
      if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    });
    $("#tech-grid").addEventListener("dragleave", event => {
      const cell = event.target.closest("[data-cell-row]");
      if (cell && !cell.contains(event.relatedTarget)) cell.classList.remove("drop-target");
    });
    $("#tech-grid").addEventListener("drop", event => {
      const cell = event.target.closest("[data-cell-row]");
      if (!cell || state.techMode !== "add") return;
      event.preventDefault();
      cell.classList.remove("drop-target");
      const id = event.dataTransfer && event.dataTransfer.getData("text/plain");
      if (!id) return;
      placeTechPoolVehicle(id, Number(cell.dataset.cellRow), Number(cell.dataset.cellColumn));
    });
    $("#save-tech").addEventListener("click", saveTech);
    $("#add-tree-to-id-grid").addEventListener("click", addTreeToIdGrid);
    $("#refresh-id-grid").addEventListener("click", () => loadIdGrid());
    $("#save-id-grid").addEventListener("click", saveIdGrid);
    $("#id-grid-search").addEventListener("input", renderIdGrid);
    $("#id-grid-pool").addEventListener("dragstart", event => {
      const card = event.target.closest("[data-id-grid-pool-id]");
      if (!card || !event.dataTransfer) return;
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", card.dataset.idGridPoolId);
    });
    $("#id-grid").addEventListener("dragstart", event => {
      const cell = event.target.closest("[data-id-grid-vehicle-id]");
      if (!cell || !event.dataTransfer) return;
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", cell.dataset.idGridVehicleId);
    });
    $("#id-grid").addEventListener("dragover", event => {
      const cell = event.target.closest("[data-id-slot]");
      if (!cell) return;
      event.preventDefault();
      cell.classList.add("drop-target");
      if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    });
    $("#id-grid").addEventListener("dragleave", event => {
      const cell = event.target.closest("[data-id-slot]");
      if (cell && !cell.contains(event.relatedTarget)) cell.classList.remove("drop-target");
    });
    $("#id-grid").addEventListener("drop", event => {
      const cell = event.target.closest("[data-id-slot]");
      if (!cell) return;
      event.preventDefault();
      cell.classList.remove("drop-target");
      const vehicleId = event.dataTransfer && event.dataTransfer.getData("text/plain");
      if (vehicleId) moveIdGridVehicle(vehicleId, Number(cell.dataset.idSlot));
    });
    $("#id-grid").addEventListener("click", event => {
      const clear = event.target.closest("[data-clear-id-slot]");
      if (!clear) return;
      state.idSlots[Number(clear.dataset.clearIdSlot)] = null;
      state.idGridDirty = true;
      renderIdGrid();
    });

    $("#run-pack").addEventListener("click", runPack);
    $("#run-pack-xml").addEventListener("click", runPackXml);
    $("#refresh-all").addEventListener("click", async () => {
      await refreshStatus();
      if (state.tab === "sources") await loadIds();
      else if (state.tab === "converted") await loadConverted();
      else if (state.tab === "validated") await loadValidatedList();
      else if (state.tab === "tech") await loadTech();
      else if (state.tab === "ids") await loadIdGrid();
      else await loadPacking();
    });
    $("#open-settings").addEventListener("click", openSettings);
    $("#close-settings").addEventListener("click", () => { $("#settings-modal").hidden = true; });
    $("#save-settings").addEventListener("click", saveSettings);
    $("#cancel-copy").addEventListener("click", closeCopyModal);
    $("#copy-cancel").addEventListener("click", closeCopyModal);
    $("#copy-overwrite").addEventListener("click", () => {
      if (state.copyId) copyToValidated(state.copyId, true);
    });
    $("#delete-cancel").addEventListener("click", closeDeleteModal);
    $("#delete-close").addEventListener("click", closeDeleteModal);
    $("#delete-confirm").addEventListener("click", deleteVehicleArchive);
  }

  async function init() {
    window.addEventListener("error", event => {
      const target = event.target;
      if (target && target !== window) {
        sendClientLog("Resource load error: " + (target.src || target.href || target.tagName));
      } else {
        sendClientLog(
          "Browser error: " + (event.message || "unknown"),
          event.error && event.error.stack
        );
      }
    }, true);
    window.addEventListener("unhandledrejection", event => {
      const reason = event.reason;
      sendClientLog(
        "Unhandled promise rejection: " + String(reason && reason.message || reason),
        reason && reason.stack
      );
    });
    bindEvents();
    emptySourceDetail();
    const status = await refreshStatus();
    await loadIds();
    if (status && !status.extractCsvExists && window.confirm(
      "Файл extract.csv отсутствует. Собрать список ID из клиентов RU и EU и запустить извлечение?"
    )) {
      await startExtract();
    }
    const modal = $("#settings-modal");
    $("#open-settings").addEventListener("dblclick", () => { modal.hidden = false; });
    state.refreshTimer = window.setInterval(async () => {
      await refreshStatus();
    }, 1400);
  }

  window.addEventListener("beforeunload", () => {
    if (state.refreshTimer) clearInterval(state.refreshTimer);
  });
  document.addEventListener("DOMContentLoaded", init);
})();
