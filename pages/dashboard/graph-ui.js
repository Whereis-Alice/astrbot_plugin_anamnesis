(() => {
  "use strict";

  /* ================================================================
     Graph UI — shared 2D/3D controller
     One filtered snapshot and selection for both renderers.
     ================================================================ */

  const state = {
    payload: null,
    graphIndex: null,
    selectedNodeId: null,
    selectedMemoryId: null,
    isLoading: false,
    hasLoadedOverview: false,
    isGraphReady: false,
    overviewMode: null, /* "limited" | "full" | null */
    viewMode: "2d",
    active: true,
    linksVisible: false,
    motion: !window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches,
    layout: 0,
    scene: null,
    viewRequest: 0,
  };

  const EXPANDED_GRAPH_LIMITS = {
    limit_memories: 24,
    limit_entries: 80,
    limit_nodes: 80,
    limit_edges: 120,
  };

  const dom = {};

  /* Node type config */
  var NODE_TYPE_LABELS = {};
  function initLabels() {
    NODE_TYPE_LABELS = {
      get topic() { return window.t("graph.nodeTopic"); },
      get person() { return window.t("graph.nodePerson"); },
      get fact() { return window.t("graph.nodeFact"); },
      get summary() { return window.t("graph.nodeSummary"); },
    };
  }

  const NODE_TYPE_COLORS = {
    topic: "#7383b5", person: "#52978f", fact: "#bd9860",
    summary: "#b98192", other: "#8a97a8",
  };

  /* ================================================================
     Bridge helpers
     ================================================================ */
  function buildEndpoint(path) {
    var cleanPath = String(path).replace(/^\/+/, "");
    if (cleanPath.startsWith("page/")) return cleanPath;
    return ("page/" + cleanPath).replace(/\/+/g, "/");
  }

  function numericId(value) {
    if (value === null || value === undefined) return null;
    if (typeof value === "string" && !value.trim()) return null;
    var id = Number(value);
    return Number.isFinite(id) ? id : null;
  }

  async function requestGraph(path, options) {
    options = options || {};
    if (typeof window.lmApiRequest === "function") {
      return unwrapGraphData(await window.lmApiRequest(path, options));
    }
    var bridge = window.AstrBotPluginPage || window.AstrBotPluginView;
    if (!bridge) throw new Error(window.t("graph.bridgeError"));
    if (typeof bridge.ready === "function") await bridge.ready();

    var method = (options.method || "GET").toUpperCase();
    if (method === "GET") {
      var qi = path.indexOf("?");
      if (qi !== -1) {
        var base = path.substring(0, qi);
        var qs = path.substring(qi + 1);
        var params = {};
        new URLSearchParams(qs).forEach(function(v, k) { params[k] = v; });
        return unwrapGraphData(await bridge.apiGet(buildEndpoint(base), params));
      }
      return unwrapGraphData(await bridge.apiGet(buildEndpoint(path), {}));
    }
    return unwrapGraphData(await bridge.apiPost(buildEndpoint(path), options.body || {}));
  }

  function unwrapGraphData(response) {
    if (response && response.status === "ok" && Object.prototype.hasOwnProperty.call(response, "data")) {
      return response.data || {};
    }
    if (response && response.status === "error") {
      throw new Error(response.message || window.t("misc.requestFailed"));
    }
    return response || {};
  }

  /* ================================================================
     Init
     ================================================================ */
  function init() {
    initLabels();
    dom.queryInput = document.getElementById("graph-query-input");
    dom.sessionInput = document.getElementById("graph-session-filter");
    dom.memoryInput = document.getElementById("graph-memory-id");
    dom.searchButton = document.getElementById("graph-search-btn");
    dom.focusButton = document.getElementById("graph-focus-btn");
    dom.overviewButton = document.getElementById("graph-overview-btn");
    dom.legend = document.getElementById("graph-legend");
    dom.canvas = document.getElementById("graph-canvas");
    dom.canvasState = document.getElementById("graph-canvas-state");
    dom.mode = document.getElementById("graph-mode");
    dom.nodeList = document.getElementById("graph-node-list");
    dom.resetCamera = document.getElementById("graph-reset-camera");
    dom.linksVisible = document.getElementById("graph-links-visible");
    dom.space = document.getElementById("graph-view-3d");
    dom.controls = document.getElementById("graph-space-controls");
    dom.motion = document.getElementById("graph-motion");
    dom.page = document.getElementById("page-graph");
    dom.dialog = document.getElementById("graph-nodes-dialog");
    dom.nodeQuery = document.getElementById("graph-nodes-query");
    dom.options = document.getElementById("graph-nodes-options");
    dom.more = document.getElementById("graph-nodes-more");

    if (!dom.canvas) return;

    dom.searchButton.addEventListener("click", runQuery);
    dom.focusButton.addEventListener("click", focusMemory);
    /* 「全量图谱」按钮可来回切换：受限概览 ↔ 全量图（#248）。 */
    dom.overviewButton.addEventListener("click", function() {
      fetchOverview(state.overviewMode !== "full");
    });
    setOverviewButtonLabel();

    dom.queryInput.addEventListener("keydown", function(e) {
      if (e.key === "Enter") { e.preventDefault(); runQuery(); }
    });
    dom.memoryInput.addEventListener("keydown", function(e) {
      if (e.key === "Enter") { e.preventDefault(); focusMemory(); }
    });

    if (window.Graph2D?.init) {
      window.Graph2D.init(dom.canvas, {
        onNodeClick: selectNode, onNodeDblClick: selectNode, onBackgroundClick: clearSelection,
      });
      state.isGraphReady = true;
      setCanvasMessage(window.t("graph.canvasDefault"), false);
    } else {
      setCanvasMessage(window.t("graph2d.moduleFail"), false);
    }
    dom.mode?.addEventListener("change", () => chooseView(dom.mode.value));
    dom.resetCamera?.addEventListener("click", () => {
      state.selectedNodeId = state.selectedMemoryId = null;
      if (state.viewMode === "3d") state.scene?.resetView();
      else window.Graph2D?.clearSelection();
      window.lmClosePeek?.();
    });
    dom.linksVisible?.addEventListener("click", () => {
      state.linksVisible = !state.linksVisible;
      dom.linksVisible.setAttribute("aria-pressed", String(state.linksVisible));
      state.scene?.setShowAllRelations(state.linksVisible);
    });
    dom.motion?.addEventListener("click", () => {
      state.motion = !state.motion;
      state.scene?.setMotionEnabled(state.motion);
      updateMotionLabel();
    });
    dom.sessionInput?.addEventListener("keydown", event => {
      if (event.key === "Enter" && !state.isLoading) {
        event.preventDefault();
        if (dom.queryInput.value.trim()) runQuery();
        else fetchOverview(state.overviewMode === "full");
      }
    });
    dom.nodeList?.addEventListener("click", () => {
      dom.nodeQuery.value = "";
      renderNodeList();
      dom.dialog.showModal();
    });
    dom.nodeQuery?.addEventListener("input", () => renderNodeList());
    dom.more?.addEventListener("click", () => renderNodeList(true));
    dom.options?.addEventListener("click", event => {
      const button = event.target.closest("[data-node-id]");
      if (!button) return;
      dom.dialog.close();
      selectNode(button.dataset.nodeId);
    });
    updateMotionLabel();
    try {
      if (localStorage.getItem(window.AnamStorage.key("graph-view")) === "3d") chooseView("3d");
    } catch { /* The current view also works without browser storage. */ }

    window.addEventListener("languagechange", function() {
      initLabels();
      setOverviewButtonLabel();
      updateMotionLabel();
      if (state.payload) renderLegend(state.payload);
      if (dom.dialog?.open) renderNodeList();
      if (state.scene) state.scene.canvas.setAttribute("aria-label", window.t("graph.view3d"));
      if (!state.payload && dom.canvasState && dom.canvasState.textContent) {
        setCanvasMessage(window.t("graph.canvasDefault"), false);
      }
    });

    /* app.js starts loading after the host Bridge reports ready. */
  }

  function updateMotionLabel() {
    if (!dom.motion) return;
    dom.motion.textContent = window.t(state.motion ? "graph.pause" : "graph.resume");
    dom.motion.setAttribute("aria-pressed", String(state.motion));
  }

  function activeRenderer() {
    return state.viewMode === "3d" ? state.scene : window.Graph2D;
  }

  window.lmSetGraphActive = function(active) {
    state.active = active;
    const spatial = state.viewMode === "3d";
    window.Graph2D?.setActive?.(active && !spatial);
    state.scene?.setActive(active && spatial);
    document.documentElement.setAttribute?.("data-graph-view", active && spatial ? "3d" : "2d");
  };

  async function chooseView(mode) {
    const request = ++state.viewRequest;
    let spatial = mode === "3d";
    dom.mode.value = spatial ? "3d" : "2d";
    if (spatial && !state.scene) {
      dom.mode.setAttribute("aria-busy", "true");
      try {
        const { default: Scene } = await import(document.getElementById("graph-3d-module").href);
        if (request !== state.viewRequest) return;
        const scene = new Scene();
        try {
          dom.space.hidden = false;
          scene.init(dom.space, {
            onNodeClick: selectNode, onBackgroundClick: clearSelection,
            onError: () => {
              if (scene !== state.scene) return;
              state.scene = window.Graph3D = null;
              scene.destroy();
              if (state.viewMode === "3d") {
                window.lmShowToast?.(window.t("graph.spaceError"), true);
                chooseView("2d");
              }
            },
          });
          scene.setMotionEnabled(state.motion);
          scene.setShowAllRelations(state.linksVisible);
          state.scene = window.Graph3D = scene;
        } catch (error) {
          if (scene.dust) scene.destroy();
          else scene.renderer?.dispose();
          dom.space.replaceChildren();
          throw error;
        }
      } catch {
        if (request !== state.viewRequest) return;
        spatial = false;
        window.lmShowToast?.(window.t("graph.spaceError"), true);
      }
    }
    if (request !== state.viewRequest) return;
    state.viewMode = spatial ? "3d" : "2d";
    dom.mode.value = state.viewMode;
    dom.mode.removeAttribute("aria-busy");
    dom.space.hidden = dom.controls.hidden = !spatial;
    dom.canvas.hidden = spatial;
    dom.page.classList.toggle("graph-space-mode", spatial);
    window.lmSetGraphActive(state.active);
    try { localStorage.setItem(window.AnamStorage.key("graph-view"), state.viewMode); } catch { /* session only */ }
    if (state.payload) {
      paintSnapshot();
      renderLegend(state.payload);
    }
  }

  function renderNodeList(append = false) {
    if (!append) {
      const query = dom.nodeQuery.value.trim().toLocaleLowerCase();
      state.matches = Array.from(state.graphIndex?.nodeMap.values() || []).filter(node =>
        [node.id, node.label, node.canonical_value, typeLabel(node.type)].join(" ").toLocaleLowerCase().includes(query)
      ).sort((a, b) => (Number(b.degree) || 0) - (Number(a.degree) || 0));
      state.shown = 0;
      dom.options.replaceChildren();
      dom.options.scrollTop = 0;
    }
    for (const node of state.matches.slice(state.shown, state.shown + 80)) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn btn-ghost memory-group-option";
      button.dataset.nodeId = String(node.id);
      button.setAttribute("aria-pressed", String(Number(node.id) === state.selectedNodeId));
      const label = document.createElement("span");
      label.textContent = node.label || node.canonical_value || window.t("graph.unnamedNode");
      const detail = document.createElement("small");
      detail.textContent = typeLabel(node.type) + " · #" + node.id;
      button.append(label, detail);
      dom.options.append(button);
      state.shown++;
    }
    if (!state.shown) dom.options.textContent = window.t("common.noData");
    dom.more.hidden = state.shown >= state.matches.length;
  }

  /* Expose for app.js lazy-load */
  window.ensureGraphScene = function() {
    /* 页面默认加载受限概览（最近记忆子图，节点/边受后端上限约束），
       避免一次性绘制全量节点与关系造成视觉毛团（#248）。 */
    if (!state.hasLoadedOverview && !state.isLoading) fetchOverview(false);
  };

  /* ================================================================
     Data Fetching
     ================================================================ */
  function getFilters() {
    return {
      session_id: dom.sessionInput ? dom.sessionInput.value.trim() || null : null,
    };
  }

  function addOptionalFilter(body, key, value) {
    if (value !== null && value !== undefined && String(value).trim()) {
      body[key] = String(value).trim();
    }
    return body;
  }

  function addExpandedLimits(target) {
    Object.entries(EXPANDED_GRAPH_LIMITS).forEach(function(entry) {
      target[entry[0]] = String(entry[1]);
    });
    return target;
  }

  async function fetchOverview(fullGraph) {
    setLoading(true);
    setCanvasMessage(window.t("graph.loadingOverview"), true);
    try {
      var filters = getFilters();
      var params = new URLSearchParams();
      if (fullGraph) params.set("full_graph", "true");
      if (filters.session_id) params.set("session_id", filters.session_id);
      var qs = params.toString();
      var payload = await requestGraph("/graph/overview" + (qs ? "?" + qs : ""));
      state.hasLoadedOverview = true;
      state.overviewMode = fullGraph ? "full" : "limited";
      setOverviewButtonLabel();
      renderPayload(payload, true);
      // 统计卡片由 renderPayload 内部统一刷新，此处不再重复请求
    } catch (e) {
      setCanvasMessage(e.message || window.t("graph.errorFetch"), false);
    } finally {
      setLoading(false);
    }
  }

  /* 按当前模式切换按钮文案（全量图谱 ↔ 受限概览），并同步 data-i18n
     供语言切换时重渲染。 */
  function setOverviewButtonLabel() {
    if (!dom.overviewButton) return;
    var key = state.overviewMode === "full" ? "graph.limitedBtn" : "graph.overviewBtn";
    var label = dom.overviewButton.querySelector ? dom.overviewButton.querySelector("span") : null;
    if (label) {
      label.setAttribute("data-i18n", key);
      label.textContent = window.t(key);
    }
    dom.overviewButton.setAttribute("data-i18n-aria", key);
  }

  async function runQuery() {
    if (state.isLoading) return; // 回车触发绕过按钮 disabled，显式防并发
    var query = dom.queryInput.value.trim();
    if (!query) { fetchOverview(false); return; }

    setLoading(true);
    setCanvasMessage(window.t("graph.loadingQuery", query), true);
    try {
      var filters = getFilters();
      var body = addExpandedLimits({ query: query });
      addOptionalFilter(body, "session_id", filters.session_id);
      var payload = await requestGraph("/graph/query", {
        method: "POST",
        body: body,
      });
      renderPayload(payload, true);
    } catch (e) {
      setCanvasMessage(e.message || window.t("graph.queryFail"), false);
    } finally {
      setLoading(false);
    }
  }

  async function focusMemory() {
    if (state.isLoading) return;
    var text = dom.memoryInput.value.trim();
    if (!text) { setCanvasMessage(window.t("graph.focusEmpty"), false); return; }
    var memoryId = Number.parseInt(text, 10);
    if (Number.isNaN(memoryId)) { setCanvasMessage(window.t("graph.focusNotInt"), false); return; }

    setLoading(true);
    setCanvasMessage(window.t("graph.loadingFocus", memoryId), true);
    try {
      var filters = getFilters();
      var body = addExpandedLimits({ memory_id: memoryId });
      addOptionalFilter(body, "session_id", filters.session_id);
      var payload = await requestGraph("/graph/query", {
        method: "POST",
        body: body,
      });
      renderPayload(payload, true);
    } catch (e) {
      setCanvasMessage(e.message || window.t("graph.focusFail"), false);
    } finally {
      setLoading(false);
    }
  }

  /* ================================================================
     Render Pipeline
     ================================================================ */
  function setLoading(loading) {
    state.isLoading = loading;
    if (dom.searchButton) dom.searchButton.disabled = loading;
    if (dom.focusButton) dom.focusButton.disabled = loading;
    if (dom.overviewButton) dom.overviewButton.disabled = loading;
    if (!loading && state.pendingMemoryId != null) {
      dom.memoryInput.value = String(state.pendingMemoryId);
      state.pendingMemoryId = null;
      queueMicrotask(focusMemory);
    }
  }
  window.lmFocusMemoryInGraph = function(id) {
    if (!dom.memoryInput) return;
    if (state.isLoading) { state.pendingMemoryId = id; return; }
    dom.memoryInput.value = String(id);
    return focusMemory();
  };

  function renderPayload(payload, focusSelection) {
    state.payload = payload;
    state.graphIndex = buildGraphIndex(payload.snapshot || {});

    state.selectedNodeId = state.selectedMemoryId = null;
    if (payload.enabled && state.graphIndex.nodeMap.size && focusSelection !== false && payload.mode !== "overview") {
      ensureSelection(payload);
    }
    if (dom.dialog?.open) renderNodeList();
    paintSnapshot();
    renderLegend(payload);
    if (window.lmFetchGraphStats) window.lmFetchGraphStats();
  }

  function paintSnapshot() {
    const payload = state.payload;
    const renderer = activeRenderer();
    if (!renderer) return;
    const generation = ++state.layout;
    const hasData = payload.enabled && state.graphIndex.nodeMap.size > 0;
    dom.nodeList.disabled = !hasData;
    dom.resetCamera.disabled = !hasData;
    renderer.selection = null;
    if (state.viewMode === "2d" && renderer.renderer) renderer.renderer._selection = null;
    setCanvasMessage(window.t(!payload.enabled ? "graph.disabledCanvas" :
      hasData ? "graph.layouting" : "graph.canvasEmpty"), Boolean(hasData));
    renderer.loadData(hasData ? payload : { snapshot: { nodes: [], edges: [] } }, {
      onLayoutDone() {
        if (generation === state.layout && hasData) setCanvasMessage("", false);
      },
    });
    if (state.selectedNodeId !== null) renderer.selectNode(state.selectedNodeId);
    else if (state.selectedMemoryId !== null) renderer.selectMemory(state.selectedMemoryId);
  }

  /* ================================================================
     Selection Logic
     ================================================================ */
  function ensureSelection(payload) {
    var selectedNodeId = numericId(state.selectedNodeId);
    if (state.graphIndex && selectedNodeId !== null && state.graphIndex.nodeMap.has(selectedNodeId)) {
      state.selectedNodeId = selectedNodeId;
      state.selectedMemoryId = null;
      return;
    }
    var selectedMemoryId = numericId(state.selectedMemoryId);
    if (state.graphIndex && selectedMemoryId !== null && state.graphIndex.memoryMap.has(selectedMemoryId)) {
      state.selectedNodeId = null;
      state.selectedMemoryId = selectedMemoryId;
      return;
    }

    state.selectedNodeId = null;
    state.selectedMemoryId = null;

    var matchedNodeIds = payload.matched_node_ids || [];
    var firstNode = matchedNodeIds.find(function(id) {
      var nodeId = numericId(id);
      return nodeId !== null && state.graphIndex && state.graphIndex.nodeMap.has(nodeId);
    });
    if (firstNode !== undefined) {
      state.selectedNodeId = numericId(firstNode);
      return;
    }

    var firstRetrieved = payload.retrieval && payload.retrieval.items && payload.retrieval.items[0];
    var firstRetrievedId = firstRetrieved ? numericId(firstRetrieved.memory_id) : null;
    if (firstRetrievedId !== null && state.graphIndex && state.graphIndex.memoryMap.has(firstRetrievedId)) {
      state.selectedMemoryId = firstRetrievedId;
      return;
    }

    var topNodes = payload.top_nodes || [];
    var topNodeId = topNodes.length ? numericId(topNodes[0].id) : null;
    if (topNodeId !== null && state.graphIndex && state.graphIndex.nodeMap.has(topNodeId)) {
      state.selectedNodeId = topNodeId;
      return;
    }

    var snapMemories = (payload.snapshot && payload.snapshot.memories) || [];
    var snapMemoryId = snapMemories.length ? numericId(snapMemories[0].memory_id) : null;
    if (snapMemoryId !== null && state.graphIndex && state.graphIndex.memoryMap.has(snapMemoryId)) {
      state.selectedMemoryId = snapMemoryId;
    }
  }

  function clearSelection() {
    if (!state.payload) return;
    state.selectedNodeId = null;
    state.selectedMemoryId = null;
    activeRenderer()?.clearSelection();
    if (window.lmClosePeek) window.lmClosePeek();
  }

  function selectNode(nodeId) {
    nodeId = numericId(nodeId);
    if (nodeId === null) return;
    if (!state.graphIndex || !state.graphIndex.nodeMap.has(nodeId)) return;
    state.selectedNodeId = nodeId;
    state.selectedMemoryId = null;

    activeRenderer()?.selectNode(nodeId);

    /* Show in peek panel */
    var node = state.graphIndex.nodeMap.get(nodeId);
    var related = Array.from(state.graphIndex.nodeToMemories.get(nodeId) || []).map(function(id) { return state.graphIndex.memoryMap.get(id); }).filter(Boolean);
    if (window.lmOpenPeekNode && node) window.lmOpenPeekNode(Object.assign({}, node, { related_memories: related }));
  }

  function selectMemory(memoryId) {
    memoryId = numericId(memoryId);
    if (memoryId === null) return;
    if (!state.graphIndex || !state.graphIndex.memoryMap.has(memoryId)) return;
    state.selectedMemoryId = memoryId;
    state.selectedNodeId = null;

    activeRenderer()?.selectMemory(memoryId);

    /* Show in peek panel */
    var memory = state.graphIndex.memoryMap.get(memoryId);
    if (window.lmState && memory) {
      var item = {
        memory_id: memoryId,
        summary: memory.summary || memory.content || "",
        content: memory.content || memory.summary || "",
        memory_type: memory.memory_type || "",
        importance: memory.importance,
        status: memory.status || "active",
        raw: memory,
      };
      if (window.lmOpenPeekMemory) window.lmOpenPeekMemory(item);
    }
  }

  /* ================================================================
     Legend
     ================================================================ */
  function renderLegend(payload) {
    if (!dom.legend) return;
    var summary = payload.summary || {};
    var nodeTypes = summary.node_type_breakdown || {};
    var relTypes = summary.relation_breakdown || {};

    const palette = state.viewMode === "3d" ? window.GraphShared.spaceColors : NODE_TYPE_COLORS;
    if (!dom.legend.replaceChildren) return;
    dom.legend.replaceChildren();
    const chip = (text, color) => {
      const el = document.createElement("span");
      el.className = "legend-chip";
      if (color) {
        const dot = document.createElement("span");
        dot.className = "dot";
        dot.style.backgroundColor = color;
        el.append(dot);
      }
      el.append(String(text));
      dom.legend.append(el);
    };
    for (const [key, count] of Object.entries(nodeTypes).sort((a,b) => b[1] - a[1])) {
      chip(typeLabel(key) + " · " + count, palette[key] || palette.other);
    }
    if (state.viewMode !== "3d") {
      for (const [key, count] of Object.entries(relTypes).sort((a,b) => b[1] - a[1]).slice(0,4)) {
        chip(relationLabel(key) + " · " + count);
      }
    }
    if (!dom.legend.childElementCount) chip(window.t("graph.legendEmpty"));
  }

  /* ================================================================
     Graph Index
     ================================================================ */
  function buildGraphIndex(snapshot) {
    var nodes = snapshot.nodes || [];
    var edges = snapshot.edges || [];
    var entries = snapshot.entries || [];
    var memories = snapshot.memories || [];

    var nodeMap = new Map(nodes.map(function(n) { return [Number(n.id), n]; }));
    var memoryMap = new Map(memories.map(function(m) { return [Number(m.memory_id), m]; }));
    var memoryToEntries = new Map();
    var memoryToNodes = new Map();
    var nodeToMemories = new Map();
    var nodeToEntries = new Map();
    var neighborMap = new Map();

    function ensureSet(map, key) {
      if (!map.has(key)) map.set(key, new Set());
      return map.get(key);
    }

    entries.forEach(function(entry) {
      var mId = Number(entry.memory_id);
      if (!memoryToEntries.has(mId)) memoryToEntries.set(mId, []);
      memoryToEntries.get(mId).push(entry);
      (entry.node_ids || []).forEach(function(nId) {
        var nodeId = Number(nId);
        ensureSet(memoryToNodes, mId).add(nodeId);
        ensureSet(nodeToMemories, nodeId).add(mId);
        if (!nodeToEntries.has(nodeId)) nodeToEntries.set(nodeId, []);
        nodeToEntries.get(nodeId).push(entry);
      });
    });

    edges.forEach(function(edge) {
      var s = Number(edge.source);
      var t = Number(edge.target);
      var mId = Number(edge.memory_id);
      ensureSet(memoryToNodes, mId).add(s);
      ensureSet(memoryToNodes, mId).add(t);
      ensureSet(nodeToMemories, s).add(mId);
      ensureSet(nodeToMemories, t).add(mId);
      ensureSet(neighborMap, s).add(t);
      ensureSet(neighborMap, t).add(s);
    });

    return {
      nodeMap: nodeMap, memoryMap: memoryMap,
      memoryToEntries: memoryToEntries, memoryToNodes: memoryToNodes,
      nodeToMemories: nodeToMemories, nodeToEntries: nodeToEntries,
      neighborMap: neighborMap, edges: edges, entries: entries,
    };
  }

  /* ================================================================
     Canvas Messages
     ================================================================ */
  function setCanvasMessage(msg, loading) {
    if (!dom.canvasState) return;
    dom.canvasState.textContent = msg || "";
    dom.canvasState.style.display = msg ? "block" : "none";
  }

  /* ================================================================
     Labels
     ================================================================ */
  function typeLabel(t) { return NODE_TYPE_LABELS[t] || t || window.t("graph.nodeUnknown"); }
  function relationLabel(t) { return String(t || "related").replace(/_/g, " ").replace(/\b\w/g, function(c) { return c.toUpperCase(); }); }

  if (!document.readyState || document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
