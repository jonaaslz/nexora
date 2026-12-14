/* Nexora Frontend Controller (Estilo ChatGPT + Modo Live Orb + Pantalla) */

(() => {
  "use strict";

  const MODE_LABELS = {
    general: "General",
    sysadmin: "Sysadmin Debian",
    redes: "Redes / Cisco",
    asir: "Apuntes ASIR",
  };

  const SHELL_LANGS = new Set(["bash", "sh", "shell", "zsh", "console", "terminal"]);

  const PROFILE_FIELDS = [
    { key: "user_name", label: "Nombre / Perfil" },
    { key: "os_distro", label: "Sistema operativo" },
    { key: "hardware", label: "Hardware del equipo" },
    { key: "network_interface", label: "Interfaz de red principal" },
    { key: "cisco_serial_port", label: "Puerto consola Cisco" },
    { key: "preferred_shell", label: "Shell preferida" },
    { key: "preferences", label: "Preferencias de respuesta", multiline: true },
    { key: "custom_notes", label: "Notas persistentes adicionales", multiline: true },
  ];

  const state = {
    currentView: "chat",
    currentSessionId: null,
    sessions: [],
    messages: [],
    pendingAttachments: [],
    models: [],
    selectedModel: localStorage.getItem("nexora_model") || "",
    selectedMode: localStorage.getItem("nexora_mode") || "general",
    autoSpeak: localStorage.getItem("nexora_auto_tts") === "true",
    isStreaming: false,
    streamAbort: null,
    pendingExecCommand: "",
    lastConsoleOutput: null,
    lastNetworkCalc: null,
    feedbackTargetMessageId: null,
    voiceCaps: { stt_backend: "browser-web-speech", tts_backend: "browser-web-speech" },
    recognition: null,
    isRecording: false,
    mediaRecorder: null,
    recordedChunks: [],
    activeAudio: null,

    // Modo Live (Esfera reactiva + Voz + Pantalla)
    liveOpen: false,
    livePhase: "idle", // idle | listening | thinking | speaking
    liveStream: null,
    liveListening: false,
    liveRecognition: null,
    liveAudioCtx: null,
    liveAnalyser: null,
    liveMicStream: null,
    liveAudioData: null,
    liveAnimFrame: null,
    liveAngle: 0,
    liveLastDesktopShot: null,
    isPullingVision: false,
  };

  const $ = (id) => document.getElementById(id);

  // -------------------------------------------------------------------------
  // Utilidades
  // -------------------------------------------------------------------------

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(message, isError = false) {
    const container = $("toast-container");
    const el = document.createElement("div");
    el.className = `toast${isError ? " error" : ""}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  async function apiJson(url, options = {}) {
    const resp = await fetch(url, options);
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const data = await resp.json();
        detail = data.detail || data.message || detail;
      } catch (_) {}
      throw new Error(detail);
    }
    return resp.json();
  }

  function switchView(viewName) {
    if (viewName === "live-trigger") {
      openLiveHud();
      return;
    }
    state.currentView = viewName;
    document.querySelectorAll(".nav-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });
    document.querySelectorAll(".view-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `view-${viewName}`);
    });
    if (viewName === "docs") loadDocuments();
    if (viewName === "memory") loadMemoryView();
  }

  // -------------------------------------------------------------------------
  // Renderizador Markdown ligero
  // -------------------------------------------------------------------------

  function renderInlineMarkdown(text) {
    let out = escapeHtml(text);
    const codeTokens = [];
    out = out.replace(/`([^`]+)`/g, (_, code) => {
      const idx = codeTokens.length;
      codeTokens.push(`<code>${code}</code>`);
      return `@@CODE_${idx}@@`;
    });
    out = out.replace(
      /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
    );
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    out = out.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    out = out.replace(/@@CODE_(\d+)@@/g, (_, idx) => codeTokens[Number(idx)] || "");
    return out;
  }

  function renderMarkdown(markdownText) {
    const raw = String(markdownText || "").replace(/\r\n?/g, "\n");
    const blocks = [];
    const placeholderText = raw.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const idx = blocks.length;
      blocks.push({ lang: (lang || "text").toLowerCase(), code: code.replace(/\n$/, "") });
      return `\n@@FENCE_${idx}@@\n`;
    });

    const lines = placeholderText.split("\n");
    const htmlParts = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();
      if (!trimmed) {
        i++;
        continue;
      }

      const fenceMatch = trimmed.match(/^@@FENCE_(\d+)@@$/);
      if (fenceMatch) {
        const blk = blocks[Number(fenceMatch[1])];
        const isShell = SHELL_LANGS.has(blk.lang);
        const encodedCode = encodeURIComponent(blk.code);
        htmlParts.push(`
          <div class="code-block-wrap">
            <div class="code-block-header">
              <span class="code-lang">${escapeHtml(blk.lang)}</span>
              <div class="code-actions">
                <button type="button" class="code-action-btn copy-code-btn" data-code="${encodedCode}">Copiar</button>
                ${
                  isShell
                    ? `<button type="button" class="code-action-btn run-debian run-code-btn" data-code="${encodedCode}">Ejecutar en Debian</button>`
                    : ""
                }
              </div>
            </div>
            <pre><code>${escapeHtml(blk.code)}</code></pre>
          </div>
        `);
        i++;
        continue;
      }

      const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) {
        const level = hMatch[1].length;
        htmlParts.push(`<h${level}>${renderInlineMarkdown(hMatch[2])}</h${level}>`);
        i++;
        continue;
      }

      if (trimmed.startsWith(">")) {
        const quoteLines = [];
        while (i < lines.length && lines[i].trim().startsWith(">")) {
          quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
          i++;
        }
        htmlParts.push(`<blockquote>${quoteLines.map(renderInlineMarkdown).join("<br>")}</blockquote>`);
        continue;
      }

      if (
        trimmed.includes("|") &&
        i + 1 < lines.length &&
        /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])
      ) {
        const splitCells = (rowStr) =>
          rowStr
            .trim()
            .replace(/^\|/, "")
            .replace(/\|$/, "")
            .split("|")
            .map((c) => c.trim());

        const headers = splitCells(trimmed);
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].trim().includes("|") && !lines[i].trim().startsWith("@@FENCE_")) {
          bodyRows.push(splitCells(lines[i]));
          i++;
        }
        const thead = `<thead><tr>${headers.map((h) => `<th>${renderInlineMarkdown(h)}</th>`).join("")}</tr></thead>`;
        const tbody = `<tbody>${bodyRows
          .map((row) => `<tr>${row.map((cell) => `<td>${renderInlineMarkdown(cell)}</td>`).join("")}</tr>`)
          .join("")}</tbody>`;
        htmlParts.push(`<table>${thead}${tbody}</table>`);
        continue;
      }

      if (/^[-*+]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^[-*+]\s+/.test(lines[i].trim())) {
          items.push(`<li>${renderInlineMarkdown(lines[i].trim().replace(/^[-*+]\s+/, ""))}</li>`);
          i++;
        }
        htmlParts.push(`<ul>${items.join("")}</ul>`);
        continue;
      }

      if (/^\d+\.\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
          items.push(`<li>${renderInlineMarkdown(lines[i].trim().replace(/^\d+\.\s+/, ""))}</li>`);
          i++;
        }
        htmlParts.push(`<ol>${items.join("")}</ol>`);
        continue;
      }

      const paraLines = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^(#{1,4}\s+|[-*+]\s+|\d+\.\s+|>|@@FENCE_)/.test(lines[i].trim())
      ) {
        paraLines.push(lines[i].trim());
        i++;
      }
      htmlParts.push(`<p>${renderInlineMarkdown(paraLines.join(" "))}</p>`);
    }

    return htmlParts.join("");
  }

  // -------------------------------------------------------------------------
  // Modelos Ollama y Telemetría
  // -------------------------------------------------------------------------

  function updateModelBadges() {
    const activeObj = state.models.find((m) => m.name === state.selectedModel);
    const livePill = $("live-model-pill");
    if (livePill) livePill.textContent = state.selectedModel || "Sin modelo";

    const hasVision = state.models.some((m) => m.is_vision);
    const pullControls = $("live-pull-controls");
    const visionInfo = $("live-vision-info-text");
    if (pullControls && visionInfo) {
      if (hasVision) {
        pullControls.classList.add("hidden");
        const vModel = state.models.find((m) => m.is_vision)?.name;
        visionInfo.innerHTML = `Visión lista con <code>${escapeHtml(vModel)}</code> (gratuito en local). Al compartir pantalla se usará automáticamente.`;
      } else {
        pullControls.classList.remove("hidden");
        visionInfo.innerHTML =
          "Todos los modelos de Ollama son gratuitos. Aún no tienes uno multimodal instalado para ver la pantalla:";
      }
    }

    const hint = $("model-hint");
    if (!hint) return;
    if (activeObj) {
      hint.textContent = activeObj.is_vision
        ? "Modelo multimodal activo (pantalla, imágenes y vídeo)."
        : hasVision
        ? "Texto activo (al mandar pantalla/imagen cambiará a visión automáticamente)."
        : "Solo texto instalado. Puedes descargar gratis qwen2.5vl:3b para visión.";
    }
  }

  async function loadModels() {
    const select = $("select-model");
    const hint = $("model-hint");
    try {
      const data = await apiJson("/api/ollama/models");
      state.models = data.models || [];
      select.innerHTML = "";

      if (!data.available || state.models.length === 0) {
        const opt = document.createElement("option");
        opt.value = state.selectedModel || "qwen2.5:7b";
        opt.textContent = data.available ? "Sin modelos instalados" : "Ollama sin conexión";
        select.appendChild(opt);
        hint.textContent = data.error || "Ejecuta `ollama pull qwen2.5:7b`";
        updateModelBadges();
        return;
      }

      for (const m of state.models) {
        const opt = document.createElement("option");
        opt.value = m.name;
        const badge = m.is_vision ? " · Visión" : "";
        opt.textContent = `${m.name} (${m.size_gb} GB${badge})`;
        select.appendChild(opt);
      }

      const exists = state.models.some((m) => m.name === state.selectedModel);
      state.selectedModel = exists ? state.selectedModel : data.recommended || state.models[0].name;
      select.value = state.selectedModel;
      localStorage.setItem("nexora_model", state.selectedModel);
      updateModelBadges();
    } catch (err) {
      hint.textContent = `Error consultando Ollama: ${err.message}`;
    }
  }

  async function pullVisionModel(modelName = "qwen2.5vl:3b") {
    if (state.isPullingVision) return;
    state.isPullingVision = true;
    const btn = $("btn-pull-vision-fast");
    const prog = $("live-pull-progress");
    btn.disabled = true;
    prog.textContent = `Iniciando descarga de ${modelName}...`;

    try {
      const resp = await fetch("/api/ollama/pull", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model: modelName }),
      });
      if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);

      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buf = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop() || "";

        for (const line of lines) {
          const t = line.trim();
          if (!t) continue;
          try {
            const evt = JSON.parse(t);
            if (evt.error) throw new Error(evt.error);
            if (evt.total && evt.completed) {
              const pct = Math.min(100, Math.round((evt.completed / evt.total) * 100));
              prog.textContent = `${evt.status || "Descargando"}: ${pct}%`;
            } else if (evt.status) {
              prog.textContent = evt.status;
            }
          } catch (e) {
            if (e.message && !e.message.includes("JSON")) throw e;
          }
        }
      }

      showToast(`${modelName} descargado y listo para ver tu pantalla.`);
      await loadModels();
    } catch (err) {
      prog.textContent = `Error: ${err.message}`;
      showToast(`Error descargando ${modelName}: ${err.message}`, true);
    } finally {
      state.isPullingVision = false;
      btn.disabled = false;
    }
  }

  async function refreshTelemetry() {
    try {
      const t = await apiJson("/api/telemetry");
      $("tel-cpu-val").textContent = `${t.cpu.percent}%`;
      $("tel-cpu-bar").style.width = `${Math.min(100, t.cpu.percent)}%`;

      $("tel-ram-val").textContent = `${t.ram.used_gb} / ${t.ram.total_gb} GB`;
      $("tel-ram-bar").style.width = `${Math.min(100, t.ram.percent)}%`;

      $("tel-disk-val").textContent = `${t.disk.percent}% (${t.disk.free_gb} GB)`;
      $("tel-disk-bar").style.width = `${Math.min(100, t.disk.percent)}%`;

      $("tel-ip").textContent = `IP: ${t.network.local_ip}`;
      $("tel-uptime").textContent = `UP: ${t.host.uptime}`;

      const pill = $("tel-ollama-pill");
      if (t.ollama.online) {
        pill.className = "status-pill online";
        pill.textContent = `Ollama (${t.ollama.model_count})`;
      } else {
        pill.className = "status-pill offline";
        pill.textContent = "Offline";
      }
    } catch (_) {}
  }

  // -------------------------------------------------------------------------
  // Sesiones y Chat
  // -------------------------------------------------------------------------

  async function loadSessions(query = "") {
    try {
      const data = await apiJson(`/api/sessions?q=${encodeURIComponent(query)}`);
      state.sessions = data.sessions || [];
      $("session-count").textContent = String(state.sessions.length);
      renderSessionList();
    } catch (err) {
      showToast(`Error cargando sesiones: ${err.message}`, true);
    }
  }

  function renderSessionList() {
    const container = $("session-list");
    container.innerHTML = "";
    if (state.sessions.length === 0) {
      container.innerHTML = '<div class="field-hint" style="padding:6px;">Sin chats todavía.</div>';
      return;
    }

    for (const s of state.sessions) {
      const item = document.createElement("div");
      item.className = `session-item${s.id === state.currentSessionId ? " active" : ""}`;
      item.setAttribute("role", "listitem");

      const titleSpan = document.createElement("span");
      titleSpan.className = "session-item-title";
      titleSpan.textContent = s.title || "Conversación";
      item.appendChild(titleSpan);

      const delBtn = document.createElement("button");
      delBtn.className = "session-del-btn";
      delBtn.title = "Eliminar conversación";
      delBtn.innerHTML = "&times;";
      delBtn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        await deleteSessionById(s.id);
      });
      item.appendChild(delBtn);

      item.addEventListener("click", () => openSession(s.id));
      container.appendChild(item);
    }
  }

  async function openSession(sessionId) {
    try {
      const data = await apiJson(`/api/sessions/${sessionId}`);
      const session = data.session;
      state.currentSessionId = session.id;
      state.messages = session.messages || [];
      if (session.mode && MODE_LABELS[session.mode]) {
        state.selectedMode = session.mode;
        $("select-mode").value = session.mode;
        $("topbar-mode-badge").textContent = MODE_LABELS[session.mode];
      }
      $("topbar-title").textContent = session.title || "Conversación";
      renderSessionList();
      renderMessages();
      switchView("chat");
    } catch (err) {
      showToast(`No se pudo abrir la sesión: ${err.message}`, true);
    }
  }

  async function renameCurrentSession() {
    if (!state.currentSessionId) return;
    const current = $("topbar-title").textContent;
    const nextTitle = prompt("Nuevo título para la conversación:", current);
    if (!nextTitle || !nextTitle.trim()) return;
    try {
      const res = await apiJson(`/api/sessions/${state.currentSessionId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: nextTitle.trim() }),
      });
      $("topbar-title").textContent = res.session.title;
      await loadSessions($("input-search-sessions").value);
    } catch (err) {
      showToast(`No se pudo renombrar: ${err.message}`, true);
    }
  }

  async function startNewChat() {
    state.currentSessionId = null;
    state.messages = [];
    $("topbar-title").textContent = "Nueva conversación";
    renderSessionList();
    renderMessages();
    switchView("chat");
    $("chat-input").focus();
  }

  async function deleteSessionById(sessionId) {
    try {
      await apiJson(`/api/sessions/${sessionId}`, { method: "DELETE" });
      if (state.currentSessionId === sessionId) {
        await startNewChat();
      }
      await loadSessions($("input-search-sessions").value);
    } catch (err) {
      showToast(`Error al eliminar conversación: ${err.message}`, true);
    }
  }

  function renderMessages() {
    const container = $("messages-container");
    const welcome = $("welcome-screen");

    if (!state.messages || state.messages.length === 0) {
      welcome.classList.remove("hidden");
      container.innerHTML = "";
      return;
    }

    welcome.classList.add("hidden");
    container.innerHTML = "";

    for (const msg of state.messages) {
      container.appendChild(buildMessageElement(msg));
    }
    scrollToBottom();
  }

  function buildMessageElement(msg) {
    const isUser = msg.role === "user";
    const turn = document.createElement("article");
    turn.className = `msg-turn ${isUser ? "user" : "assistant"}`;
    if (msg.id) turn.dataset.messageId = msg.id;

    if (isUser) {
      const bubble = document.createElement("div");
      bubble.className = "msg-bubble";

      if (msg.attachments && msg.attachments.length > 0) {
        const grid = document.createElement("div");
        grid.className = "msg-attachments-grid";
        for (const att of msg.attachments) {
          const card = document.createElement("div");
          card.className = "msg-att-card";
          const thumbs = att.thumbnails || [];
          if (thumbs.length > 0) {
            const thumbsRow = document.createElement("div");
            thumbsRow.className = "msg-att-thumbs";
            for (const src of thumbs) {
              const img = document.createElement("img");
              img.src = src;
              img.alt = att.filename || "adjunto";
              thumbsRow.appendChild(img);
            }
            card.appendChild(thumbsRow);
          }
          const caption = document.createElement("div");
          caption.className = "msg-att-caption";
          caption.textContent = `${att.filename} · ${att.summary || att.media_type}`;
          card.appendChild(caption);
          grid.appendChild(card);
        }
        bubble.appendChild(grid);
      }

      const body = document.createElement("div");
      body.className = "md-body";
      body.innerHTML = `<p>${escapeHtml(msg.content).replace(/\n/g, "<br>")}</p>`;
      bubble.appendChild(body);
      turn.appendChild(bubble);
      return turn;
    }

    // Turno de Nexora estilo ChatGPT: icono orb a la izquierda + texto limpio sobre canvas
    const row = document.createElement("div");
    row.className = "msg-assistant-row";

    const avatar = document.createElement("div");
    avatar.className = "msg-avatar-orb";
    avatar.setAttribute("aria-hidden", "true");
    row.appendChild(avatar);

    const contentCol = document.createElement("div");
    contentCol.className = "msg-assistant-content";

    const body = document.createElement("div");
    body.className = "md-body";
    body.innerHTML = renderMarkdown(msg.content || "");
    contentCol.appendChild(body);

    if (msg.sources && msg.sources.length > 0) {
      const sourcesRow = document.createElement("div");
      sourcesRow.className = "sources-row";
      const seen = new Set();
      for (const s of msg.sources) {
        const key = `${s.filename}#${s.chunk_index}`;
        if (seen.has(key)) continue;
        seen.add(key);
        const chip = document.createElement("span");
        chip.className = "source-chip";
        chip.title = s.excerpt || "";
        chip.textContent = `Fuente: ${s.filename} (#${Number(s.chunk_index) + 1})`;
        sourcesRow.appendChild(chip);
      }
      contentCol.appendChild(sourcesRow);
    }

    if (msg.id && !msg.streaming) {
      const actions = document.createElement("div");
      actions.className = "msg-actions";

      const copyRespBtn = document.createElement("button");
      copyRespBtn.className = "msg-action-btn";
      copyRespBtn.textContent = "Copiar";
      copyRespBtn.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(msg.content || "");
          copyRespBtn.textContent = "Copiado ✓";
          setTimeout(() => (copyRespBtn.textContent = "Copiar"), 1400);
        } catch (_) {}
      });
      actions.appendChild(copyRespBtn);

      const speakBtn = document.createElement("button");
      speakBtn.className = "msg-action-btn";
      speakBtn.textContent = "Escuchar";
      speakBtn.addEventListener("click", () => speakText(msg.content));
      actions.appendChild(speakBtn);

      const helpfulBtn = document.createElement("button");
      helpfulBtn.className = `msg-action-btn${msg.feedback_status === "helpful" ? " active-helpful" : ""}`;
      helpfulBtn.textContent = msg.feedback_status === "helpful" ? "Útil ✓" : "Útil";
      helpfulBtn.addEventListener("click", () => submitHelpfulFeedback(msg.id, helpfulBtn));
      actions.appendChild(helpfulBtn);

      const correctBtn = document.createElement("button");
      correctBtn.className = `msg-action-btn${msg.feedback_status === "corrected" ? " active-corrected" : ""}`;
      correctBtn.textContent = msg.feedback_status === "corrected" ? "Corregida ✓" : "Corregir";
      correctBtn.addEventListener("click", () => openCorrectionModal(msg.id));
      actions.appendChild(correctBtn);

      contentCol.appendChild(actions);
    }

    row.appendChild(contentCol);
    turn.appendChild(row);
    return turn;
  }

  function scrollToBottom() {
    const scroller = $("chat-scroll");
    scroller.scrollTop = scroller.scrollHeight;
  }

  // -------------------------------------------------------------------------
  // Multimedia
  // -------------------------------------------------------------------------

  async function handleMediaFiles(fileList) {
    const files = Array.from(fileList || []);
    if (files.length === 0) return;

    const status = $("composer-status");
    const statusText = $("composer-status-text");
    status.classList.remove("hidden");
    statusText.textContent = "Procesando multimedia (optimizado CPU, limpiando temporales)...";

    try {
      const formData = new FormData();
      for (const f of files) formData.append("files", f);
      const data = await apiJson("/api/media/prepare", { method: "POST", body: formData });
      for (const item of data.items || []) state.pendingAttachments.push(item);
      renderAttachmentTray();
    } catch (err) {
      showToast(`Error adjuntando archivo: ${err.message}`, true);
    } finally {
      if (!state.isStreaming) status.classList.add("hidden");
    }
  }

  async function captureSingleScreenForChat() {
    try {
      let item = captureLiveVideoFrame();
      if (!item && navigator.mediaDevices?.getDisplayMedia) {
        const stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
        try {
          const video = document.createElement("video");
          video.srcObject = stream;
          video.muted = true;
          await video.play();
          await new Promise((r) => setTimeout(r, 180));
          item = videoElementToAttachment(video, "pantalla_capturada.jpg");
        } finally {
          stream.getTracks().forEach((t) => t.stop());
        }
      }
      if (!item) {
        const res = await apiJson("/api/sysadmin/screenshot", { method: "POST" });
        item = res.item;
      }
      if (item) {
        state.pendingAttachments.push(item);
        renderAttachmentTray();
        showToast("Captura de pantalla adjuntada.");
      }
    } catch (err) {
      if (err.name !== "AbortError" && err.name !== "NotAllowedError") {
        showToast(`No se pudo capturar pantalla: ${err.message}`, true);
      }
    }
  }

  function renderAttachmentTray() {
    const tray = $("attachment-tray");
    if (state.pendingAttachments.length === 0) {
      tray.classList.add("hidden");
      tray.innerHTML = "";
      return;
    }

    tray.classList.remove("hidden");
    tray.innerHTML = "";
    state.pendingAttachments.forEach((att, idx) => {
      const chip = document.createElement("div");
      chip.className = "att-chip";
      const thumb = (att.thumbnails && att.thumbnails[0]) || "";
      chip.innerHTML = `
        ${thumb ? `<img src="${thumb}" alt="${escapeHtml(att.filename)}" />` : ""}
        <div class="att-chip-info">
          <span class="att-chip-name">${escapeHtml(att.filename)}</span>
          <span class="att-chip-meta">${escapeHtml(att.summary || att.media_type)}</span>
        </div>
        <button type="button" class="att-remove-btn" title="Quitar adjunto">&times;</button>
      `;
      chip.querySelector(".att-remove-btn").addEventListener("click", () => {
        state.pendingAttachments.splice(idx, 1);
        renderAttachmentTray();
      });
      tray.appendChild(chip);
    });
  }

  // -------------------------------------------------------------------------
  // Envío de Chat + Streaming NDJSON
  // -------------------------------------------------------------------------

  async function sendChatMessage(overridePrompt = null, extraAttachments = null, options = {}) {
    if (state.isStreaming) return "";
    const input = $("chat-input");
    const text = (overridePrompt !== null ? overridePrompt : input.value).trim();
    const attachments = extraAttachments !== null ? extraAttachments : [...state.pendingAttachments];
    const isLive = Boolean(options.liveMode);
    const requireVision = Boolean(options.requireVision);

    if (!text && attachments.length === 0) return "";

    if (overridePrompt === null) {
      input.value = "";
      autoResizeTextarea();
    }
    if (extraAttachments === null) {
      state.pendingAttachments = [];
      renderAttachmentTray();
    }

    const userMsg = {
      id: `local-u-${Date.now()}`,
      role: "user",
      content: text || "Analiza lo que aparece en pantalla.",
      attachments,
    };
    const assistantMsg = {
      id: `local-a-${Date.now()}`,
      role: "assistant",
      content: "",
      sources: [],
      streaming: true,
    };

    state.messages.push(userMsg, assistantMsg);
    renderMessages();

    const container = $("messages-container");
    const assistantTurnEl = container.lastElementChild;
    const assistantBodyEl = assistantTurnEl?.querySelector(".md-body");

    state.isStreaming = true;
    state.streamAbort = new AbortController();
    $("btn-send").classList.add("hidden");
    $("btn-stop").classList.remove("hidden");
    $("composer-status").classList.remove("hidden");
    $("composer-status-text").textContent = `Nexora pensando (${state.selectedModel || "Ollama"})...`;

    let finalFullContent = "";
    let finalSources = [];
    let realAssistantId = null;

    try {
      const resp = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: state.streamAbort.signal,
        body: JSON.stringify({
          session_id: state.currentSessionId,
          message: text,
          model: state.selectedModel,
          mode: state.selectedMode,
          use_rag: $("toggle-rag").checked,
          live_mode: isLive,
          require_vision: requireVision,
          attachments,
        }),
      });

      if (!resp.ok || !resp.body) {
        let errTxt = `HTTP ${resp.status}`;
        try {
          const j = await resp.json();
          errTxt = j.detail || errTxt;
        } catch (_) {}
        throw new Error(errTxt);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() || "";

        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed) continue;
          let evt;
          try {
            evt = JSON.parse(trimmed);
          } catch (_) {
            continue;
          }

          if (evt.type === "meta") {
            state.currentSessionId = evt.session_id;
            finalSources = evt.sources || [];
            assistantMsg.sources = finalSources;
            if (evt.vision_notice) showToast(evt.vision_notice);
          } else if (evt.type === "token") {
            finalFullContent += evt.content || "";
            assistantMsg.content = finalFullContent;
            if (assistantBodyEl) {
              assistantBodyEl.innerHTML = renderMarkdown(finalFullContent);
              scrollToBottom();
            }
            if (isLive && state.liveOpen) {
              $("live-ai-caption").innerHTML = renderMarkdown(finalFullContent);
            }
          } else if (evt.type === "error") {
            finalFullContent = `**Error:** ${evt.message}`;
            assistantMsg.content = finalFullContent;
            showToast(evt.message, true);
          } else if (evt.type === "done") {
            realAssistantId = evt.assistant_message_id;
            finalFullContent = evt.full_content || finalFullContent;
            finalSources = evt.sources || finalSources;
          }
        }
      }
    } catch (err) {
      if (err.name === "AbortError") {
        finalFullContent = finalFullContent || "_Generación detenida por el usuario._";
      } else {
        finalFullContent = `**Error de conexión:** ${err.message}`;
        showToast(err.message, true);
      }
    } finally {
      state.isStreaming = false;
      state.streamAbort = null;
      $("btn-send").classList.remove("hidden");
      $("btn-stop").classList.add("hidden");
      $("composer-status").classList.add("hidden");

      assistantMsg.id = realAssistantId || assistantMsg.id;
      assistantMsg.content = finalFullContent;
      assistantMsg.sources = finalSources;
      assistantMsg.streaming = false;

      if (state.currentSessionId) {
        await loadSessions($("input-search-sessions").value);
        const curr = state.sessions.find((s) => s.id === state.currentSessionId);
        if (curr) $("topbar-title").textContent = curr.title;
      }
      renderMessages();

      if (!isLive && state.autoSpeak && finalFullContent && !finalFullContent.startsWith("**Error")) {
        speakText(finalFullContent);
      }
    }
    return finalFullContent;
  }

  // -------------------------------------------------------------------------
  // MODO LIVE: Esfera Holográfica estilo ChatGPT Voice + J.A.R.V.I.S.
  // -------------------------------------------------------------------------

  function setLivePhase(phase) {
    state.livePhase = phase;
    const badge = $("live-state-badge");
    if (!badge) return;
    const labels = {
      idle: "EN ESPERA",
      listening: "ESCUCHANDO...",
      thinking: "PROCESANDO...",
      speaking: "HABLANDO...",
    };
    badge.className = `live-state-badge ${phase}`;
    badge.textContent = labels[phase] || "EN ESPERA";
  }

  function openLiveHud() {
    state.liveOpen = true;
    $("live-hud-overlay").classList.remove("hidden");
    updateModelBadges();
    setLivePhase("idle");
    startLiveAvatarLoop();
  }

  function closeLiveHud() {
    state.liveOpen = false;
    stopLiveVoice();
    stopSpeaking();
    if (state.liveAnimFrame) {
      cancelAnimationFrame(state.liveAnimFrame);
      state.liveAnimFrame = null;
    }
    $("live-hud-overlay").classList.add("hidden");
  }

  function startLiveAvatarLoop() {
    const canvas = $("live-avatar-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");

    const render = () => {
      if (!state.liveOpen) return;
      const t = performance.now() * 0.001;
      state.liveAngle += state.livePhase === "thinking" ? 0.04 : state.livePhase === "speaking" ? 0.024 : 0.01;

      const w = canvas.width;
      const h = canvas.height;
      const cx = w / 2;
      const cy = h / 2;
      ctx.clearRect(0, 0, w, h);

      let energy = 0.08;
      if (state.livePhase === "listening" && state.liveAnalyser && state.liveAudioData) {
        state.liveAnalyser.getByteFrequencyData(state.liveAudioData);
        const avg = state.liveAudioData.reduce((a, b) => a + b, 0) / state.liveAudioData.length;
        energy = Math.min(1, avg / 90);
      } else if (state.livePhase === "speaking") {
        energy = 0.35 + 0.35 * Math.abs(Math.sin(t * 7.5));
      } else if (state.livePhase === "thinking") {
        energy = 0.25 + 0.15 * Math.sin(t * 5.0);
      }

      const palette =
        state.livePhase === "listening"
          ? { main: "#4ade80", soft: "rgba(74, 222, 128, 0.32)", core: "#bbf7d0" }
          : state.livePhase === "thinking"
          ? { main: "#fbbf24", soft: "rgba(251, 191, 36, 0.30)", core: "#fef3c7" }
          : { main: "#38bdf8", soft: "rgba(56, 189, 248, 0.34)", core: "#e0f2fe" };

      // 1. Halo atmosférico suave
      const glow = ctx.createRadialGradient(cx, cy, 24, cx, cy, 155);
      glow.addColorStop(0, palette.soft);
      glow.addColorStop(1, "rgba(20, 20, 20, 0)");
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(cx, cy, 155, 0, Math.PI * 2);
      ctx.fill();

      // 2. Anillo orbital exterior fino
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(state.liveAngle);
      ctx.strokeStyle = palette.main;
      ctx.globalAlpha = 0.65;
      ctx.lineWidth = 1.6;
      for (let s = 0; s < 4; s++) {
        ctx.beginPath();
        ctx.arc(0, 0, 134, s * (Math.PI / 2) + 0.15, s * (Math.PI / 2) + 1.15);
        ctx.stroke();
      }
      ctx.restore();

      // 3. Espectro radial de 72 barras fluidas
      const bars = 72;
      const baseR = 88;
      ctx.save();
      ctx.translate(cx, cy);
      for (let b = 0; b < bars; b++) {
        const theta = (b / bars) * Math.PI * 2;
        let amp = 3 + energy * 15 * (0.5 + 0.5 * Math.sin(b * 0.35 + t * 5.5));
        if (state.livePhase === "listening" && state.liveAudioData) {
          const idx = b % state.liveAudioData.length;
          amp = 3 + (state.liveAudioData[idx] / 255) * 32;
        }
        const x1 = Math.cos(theta) * baseR;
        const y1 = Math.sin(theta) * baseR;
        const x2 = Math.cos(theta) * (baseR + amp);
        const y2 = Math.sin(theta) * (baseR + amp);
        ctx.strokeStyle = b % 3 === 0 ? palette.core : palette.main;
        ctx.globalAlpha = 0.45 + Math.min(0.55, amp / 28);
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
      }
      ctx.restore();

      // 4. Esfera central orgánica (morfología fluida estilo ChatGPT Voice + J.A.R.V.I.S.)
      const sphereR = 58 + energy * 10;
      const orbGrad = ctx.createRadialGradient(cx - 14, cy - 16, 6, cx, cy, sphereR);
      orbGrad.addColorStop(0, palette.core);
      orbGrad.addColorStop(0.55, palette.main);
      orbGrad.addColorStop(1, "rgba(12, 24, 38, 0.92)");

      ctx.save();
      ctx.fillStyle = orbGrad;
      ctx.beginPath();
      const pts = 64;
      for (let p = 0; p <= pts; p++) {
        const ang = (p / pts) * Math.PI * 2;
        const wobble =
          Math.sin(ang * 3 + t * 3.2) * (1.8 + energy * 5.5) +
          Math.cos(ang * 5 - t * 2.4) * (1.2 + energy * 3.5);
        const rr = sphereR + wobble;
        const px = cx + Math.cos(ang) * rr;
        const py = cy + Math.sin(ang) * rr;
        if (p === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      ctx.fill();

      // Cintas de onda armónica internas dentro de la esfera
      ctx.clip();
      ctx.strokeStyle = "rgba(255, 255, 255, 0.42)";
      ctx.lineWidth = 1.6;
      for (let wIdx = 0; wIdx < 3; wIdx++) {
        ctx.beginPath();
        for (let x = -sphereR - 10; x <= sphereR + 10; x += 4) {
          const waveY =
            Math.sin(x * 0.06 + t * (3.5 + wIdx) + wIdx * 1.4) * (6 + energy * 16);
          if (x === -sphereR - 10) ctx.moveTo(cx + x, cy + waveY);
          else ctx.lineTo(cx + x, cy + waveY);
        }
        ctx.stroke();
      }
      ctx.restore();

      state.liveAnimFrame = requestAnimationFrame(render);
    };

    if (state.liveAnimFrame) cancelAnimationFrame(state.liveAnimFrame);
    state.liveAnimFrame = requestAnimationFrame(render);
  }

  function videoElementToAttachment(videoEl, filename = "pantalla_en_vivo.jpg") {
    const vw = videoEl.videoWidth || 0;
    const vh = videoEl.videoHeight || 0;
    if (!vw || !vh) return null;

    const maxPx = 1024;
    let outW = vw;
    let outH = vh;
    if (Math.max(vw, vh) > maxPx) {
      const scale = maxPx / Math.max(vw, vh);
      outW = Math.max(1, Math.round(vw * scale));
      outH = Math.max(1, Math.round(vh * scale));
    }

    const canvas = document.createElement("canvas");
    canvas.width = outW;
    canvas.height = outH;
    canvas.getContext("2d").drawImage(videoEl, 0, 0, outW, outH);

    const dataUrl = canvas.toDataURL("image/jpeg", 0.84);
    const rawB64 = dataUrl.split(",")[1] || "";

    const tCanvas = document.createElement("canvas");
    const tW = Math.min(300, outW);
    const tH = Math.max(1, Math.round((outH * tW) / outW));
    tCanvas.width = tW;
    tCanvas.height = tH;
    tCanvas.getContext("2d").drawImage(canvas, 0, 0, tW, tH);

    return {
      filename,
      media_type: "image",
      mime_type: "image/jpeg",
      width: outW,
      height: outH,
      frame_count: 1,
      duration_sec: 0.0,
      summary: `Pantalla en vivo (${outW}×${outH}px)`,
      frames_b64: [rawB64],
      thumbnails: [tCanvas.toDataURL("image/jpeg", 0.72)],
    };
  }

  function captureLiveVideoFrame() {
    if (!state.liveStream) return null;
    const video = $("live-screen-video");
    if (!video || video.readyState < 2) return null;
    return videoElementToAttachment(video, "pantalla_en_vivo.jpg");
  }

  async function startLiveScreenShare() {
    if (!navigator.mediaDevices?.getDisplayMedia) {
      showToast("Tu navegador no permite compartir pantalla; usando captura del escritorio.", false);
      await captureLiveDesktopFallback();
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: { ideal: 5, max: 15 } },
        audio: false,
      });
      state.liveStream = stream;
      state.liveLastDesktopShot = null;
      const video = $("live-screen-video");
      video.srcObject = stream;
      await video.play();

      video.classList.remove("hidden");
      $("live-screen-snapshot").classList.add("hidden");
      $("live-screen-placeholder").classList.add("hidden");
      $("btn-live-share-screen").classList.add("hidden");
      $("btn-live-stop-screen").classList.remove("hidden");
      $("live-screen-status").textContent = "Pantalla compartida en tiempo real";

      stream.getVideoTracks()[0]?.addEventListener("ended", stopLiveScreenShare);
      showToast("Pantalla compartida con Nexora.");
    } catch (err) {
      if (err.name !== "AbortError" && err.name !== "NotAllowedError") {
        showToast(`Error compartiendo pantalla: ${err.message}`, true);
      }
    }
  }

  function stopLiveScreenShare() {
    if (state.liveStream) {
      state.liveStream.getTracks().forEach((t) => t.stop());
      state.liveStream = null;
    }
    const video = $("live-screen-video");
    video.srcObject = null;
    video.classList.add("hidden");
    if (!state.liveLastDesktopShot) {
      $("live-screen-placeholder").classList.remove("hidden");
    }
    $("btn-live-share-screen").classList.remove("hidden");
    $("btn-live-stop-screen").classList.add("hidden");
    $("live-screen-status").textContent = "Pantalla no compartida";
  }

  async function captureLiveDesktopFallback() {
    try {
      const res = await apiJson("/api/sysadmin/screenshot", { method: "POST" });
      state.liveLastDesktopShot = res.item;
      const img = $("live-screen-snapshot");
      img.src = `data:image/jpeg;base64,${res.item.frames_b64[0]}`;
      img.classList.remove("hidden");
      $("live-screen-video").classList.add("hidden");
      $("live-screen-placeholder").classList.add("hidden");
      $("live-screen-status").textContent = `Captura lista (${res.item.width}×${res.item.height}px)`;
      showToast("Captura de pantalla lista.");
      return res.item;
    } catch (err) {
      showToast(err.message, true);
      return null;
    }
  }

  async function initMicAnalyser() {
    if (state.liveAnalyser || !navigator.mediaDevices?.getUserMedia) return;
    try {
      const micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const src = ctx.createMediaStreamSource(micStream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 64;
      src.connect(analyser);
      state.liveMicStream = micStream;
      state.liveAudioCtx = ctx;
      state.liveAnalyser = analyser;
      state.liveAudioData = new Uint8Array(analyser.frequencyBinCount);
    } catch (_) {}
  }

  async function runLiveTurn(userPrompt, forceScreen = false) {
    if (state.isStreaming) return;
    const promptText = (userPrompt || "").trim();
    if (!promptText && !forceScreen) return;

    $("live-user-caption").textContent = promptText || "(Analizando lo que hay en pantalla...)";
    $("live-ai-caption").textContent = "Procesando...";
    setLivePhase("thinking");

    const attachments = [];
    const includeScreen = forceScreen || $("live-auto-screen-toggle").checked;
    if (includeScreen) {
      let frame = captureLiveVideoFrame();
      if (!frame && state.liveLastDesktopShot) {
        frame = state.liveLastDesktopShot;
        state.liveLastDesktopShot = null;
      }
      if (!frame && forceScreen) {
        frame = await captureLiveDesktopFallback();
      }
      if (frame) attachments.push(frame);
    }

    const effectiveMsg =
      promptText ||
      "Observa atentamente mi pantalla actual, describe brevemente qué ves y dime en qué puedes ayudarme o si detectas algún error.";

    const reply = await sendChatMessage(effectiveMsg, attachments, {
      liveMode: true,
      requireVision: forceScreen,
    });
    if (reply && state.liveOpen) {
      $("live-ai-caption").innerHTML = renderMarkdown(reply);
      if (!reply.startsWith("**Error")) {
        setLivePhase("speaking");
        await speakText(reply);
      }
    }

    if (state.liveOpen) {
      setLivePhase("idle");
      if ($("live-continuous-toggle").checked && !state.liveListening) {
        startLiveVoice();
      }
    }
  }

  async function startLiveVoice() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      showToast(
        "El dictado directo del navegador no está disponible aquí. Usa la caja de texto del HUD o Chrome/Chromium.",
        true
      );
      return;
    }

    if (state.liveListening && state.liveRecognition) {
      state.liveRecognition.stop();
      return;
    }

    stopSpeaking();
    await initMicAnalyser();

    const rec = new SpeechRec();
    rec.lang = "es-ES";
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    state.liveRecognition = rec;
    state.liveListening = true;

    $("btn-live-talk").classList.add("active");
    $("btn-live-talk-label").textContent = "Escuchando... (pulsa para parar)";
    setLivePhase("listening");

    let finalTranscript = "";
    rec.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const piece = event.results[i][0]?.transcript || "";
        if (event.results[i].isFinal) finalTranscript += piece + " ";
        else interim += piece;
      }
      $("live-user-caption").textContent = (finalTranscript + interim).trim() || "Escuchando...";
    };

    rec.onerror = (event) => {
      if (event.error !== "no-speech" && event.error !== "aborted") {
        showToast(`Error de micrófono: ${event.error}`, true);
      }
    };

    rec.onend = async () => {
      state.liveListening = false;
      $("btn-live-talk").classList.remove("active");
      $("btn-live-talk-label").textContent = "Hablar con Nexora";

      const clean = finalTranscript.trim();
      if (clean && state.liveOpen) {
        await runLiveTurn(clean, false);
      } else if (state.liveOpen) {
        setLivePhase("idle");
      }
    };

    rec.start();
  }

  function stopLiveVoice() {
    if (state.liveRecognition && state.liveListening) {
      try { state.liveRecognition.stop(); } catch (_) {}
    }
    state.liveListening = false;
    $("btn-live-talk")?.classList.remove("active");
    if ($("btn-live-talk-label")) $("btn-live-talk-label").textContent = "Hablar con Nexora";
    if (state.liveMicStream) {
      state.liveMicStream.getTracks().forEach((t) => t.stop());
      state.liveMicStream = null;
      state.liveAnalyser = null;
    }
    if (state.liveAudioCtx) {
      state.liveAudioCtx.close().catch(() => {});
      state.liveAudioCtx = null;
    }
  }

  // -------------------------------------------------------------------------
  // Retroalimentación, Memoria, RAG, Redes y Consola
  // -------------------------------------------------------------------------

  async function submitHelpfulFeedback(messageId, btnEl) {
    try {
      await apiJson("/api/memory/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message_id: messageId, rating: "helpful", rule_text: "" }),
      });
      const target = state.messages.find((m) => m.id === messageId);
      if (target) target.feedback_status = "helpful";
      if (btnEl) {
        btnEl.classList.add("active-helpful");
        btnEl.textContent = "Útil ✓";
      }
      showToast("Marcado como útil con su contexto.");
    } catch (err) {
      showToast(`Error guardando valoración: ${err.message}`, true);
    }
  }

  function openCorrectionModal(messageId) {
    const idx = state.messages.findIndex((m) => m.id === messageId);
    if (idx < 0) return;

    const assistantMsg = state.messages[idx];
    let prevUserMsg = null;
    for (let i = idx - 1; i >= 0; i--) {
      if (state.messages[i].role === "user") {
        prevUserMsg = state.messages[i];
        break;
      }
    }

    state.feedbackTargetMessageId = messageId;
    const ctxBox = $("modal-fb-context");
    const attText =
      prevUserMsg?.attachments?.length > 0
        ? prevUserMsg.attachments.map((a) => `${a.filename} (${a.summary || a.media_type})`).join(", ")
        : "Sin adjuntos";

    ctxBox.innerHTML = `
      <div><strong>Tu petición:</strong> ${escapeHtml((prevUserMsg?.content || "").slice(0, 260))}</div>
      <div style="margin-top:4px;"><strong>Adjuntos:</strong> ${escapeHtml(attText)}</div>
      <div style="margin-top:4px;"><strong>Respuesta original:</strong> ${escapeHtml((assistantMsg.content || "").slice(0, 260))}...</div>
    `;
    $("modal-fb-rule").value = "";
    $("modal-feedback").classList.remove("hidden");
    $("modal-fb-rule").focus();
  }

  async function saveCorrectionFeedback() {
    const ruleText = $("modal-fb-rule").value.trim();
    if (!ruleText) {
      showToast("Escribe qué debe corregir o recordar Nexora.", true);
      return;
    }
    try {
      await apiJson("/api/memory/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message_id: state.feedbackTargetMessageId,
          rating: "correction",
          rule_text: ruleText,
        }),
      });
      const target = state.messages.find((m) => m.id === state.feedbackTargetMessageId);
      if (target) target.feedback_status = "corrected";
      $("modal-feedback").classList.add("hidden");
      renderMessages();
      showToast("Corrección guardada con el contexto completo del turno.");
    } catch (err) {
      showToast(`Error guardando corrección: ${err.message}`, true);
    }
  }

  async function loadMemoryView() {
    try {
      const [profData, rulesData] = await Promise.all([
        apiJson("/api/memory/profile"),
        apiJson("/api/memory/rules"),
      ]);
      renderProfileForm(profData.profile || {});
      renderRulesList(rulesData.rules || []);
    } catch (err) {
      showToast(`Error cargando memoria: ${err.message}`, true);
    }
  }

  function renderProfileForm(profile) {
    const form = $("profile-form");
    form.innerHTML = "";
    for (const f of PROFILE_FIELDS) {
      const group = document.createElement("div");
      group.className = "field-group";
      const label = document.createElement("label");
      label.setAttribute("for", `prof-${f.key}`);
      label.textContent = f.label;
      group.appendChild(label);

      const input = f.multiline ? document.createElement("textarea") : document.createElement("input");
      input.id = `prof-${f.key}`;
      input.name = f.key;
      input.className = "text-input";
      if (f.multiline) input.rows = 3;
      else input.type = "text";
      input.value = profile[f.key] || "";
      group.appendChild(input);
      form.appendChild(group);
    }
  }

  async function saveProfileForm() {
    const payload = {};
    for (const f of PROFILE_FIELDS) {
      const el = $(`prof-${f.key}`);
      if (el) payload[f.key] = el.value;
    }
    try {
      await apiJson("/api/memory/profile", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile: payload }),
      });
      showToast("Perfil y entorno actualizados en SQLite.");
    } catch (err) {
      showToast(`Error guardando perfil: ${err.message}`, true);
    }
  }

  function renderRulesList(rules) {
    const container = $("rules-list");
    $("rules-count").textContent = `${rules.length} regla(s)`;
    container.innerHTML = "";
    if (rules.length === 0) {
      container.innerHTML = '<div class="field-hint">Aún no has guardado correcciones ni valoraciones.</div>';
      return;
    }

    for (const r of rules) {
      const card = document.createElement("div");
      card.className = "rule-card";
      const badge = r.rating === "correction" ? "CORRECCIÓN" : "ÚTIL";
      card.innerHTML = `
        <div class="rule-card-top">
          <div class="rule-meta" style="margin-top:0;">
            <span class="mode-badge">${badge}</span>
            <span class="count-pill">Modo: ${escapeHtml(r.mode)}</span>
            <span class="count-pill">${escapeHtml((r.created_at || "").slice(0, 10))}</span>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <label class="toggle-chip">
              <input type="checkbox" class="rule-active-toggle" ${r.active ? "checked" : ""} />
              <span>Activa</span>
            </label>
            <button class="btn-secondary btn-sm rule-edit-btn">Editar</button>
            <button class="btn-danger btn-sm rule-del-btn">Borrar</button>
          </div>
        </div>
        <div style="width:100%;font-size:13.5px;">${escapeHtml(r.rule_text)}</div>
        <details class="rule-context-box">
          <summary style="cursor:pointer;">Ver contexto completo del turno</summary>
          <div style="margin-top:6px;"><strong>Petición:</strong> ${escapeHtml(r.user_prompt_context || "—")}</div>
          <div><strong>Adjuntos:</strong> ${escapeHtml(r.attachments_context || "Ninguno")}</div>
          <div><strong>Respuesta original:</strong> ${escapeHtml((r.assistant_response_context || "").slice(0, 380))}</div>
        </details>
      `;

      card.querySelector(".rule-active-toggle").addEventListener("change", async (ev) => {
        await apiJson(`/api/memory/rules/${r.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ active: ev.target.checked }),
        });
        showToast(ev.target.checked ? "Regla activada." : "Regla desactivada.");
      });

      card.querySelector(".rule-edit-btn").addEventListener("click", async () => {
        const nextText = prompt("Editar regla aprendida:", r.rule_text);
        if (nextText === null || !nextText.trim()) return;
        await apiJson(`/api/memory/rules/${r.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rule_text: nextText.trim() }),
        });
        await loadMemoryView();
        showToast("Regla actualizada.");
      });

      card.querySelector(".rule-del-btn").addEventListener("click", async () => {
        await apiJson(`/api/memory/rules/${r.id}`, { method: "DELETE" });
        await loadMemoryView();
        showToast("Regla eliminada.");
      });

      container.appendChild(card);
    }
  }

  async function loadDocuments() {
    try {
      const data = await apiJson("/api/docs");
      const docs = data.documents || [];
      const list = $("docs-list");
      list.innerHTML = "";
      if (docs.length === 0) {
        list.innerHTML = '<div class="panel-card">No hay documentos indexados en <code>./docs/</code>.</div>';
        return;
      }

      for (const doc of docs) {
        const card = document.createElement("div");
        card.className = "doc-card";
        const kb = Math.max(1, Math.round((doc.file_size || 0) / 1024));
        card.innerHTML = `
          <div>
            <strong>${escapeHtml(doc.filename)}</strong>
            <div class="doc-meta">
              <span>Tipo: ${escapeHtml((doc.file_type || "").toUpperCase())}</span>
              <span>Fragmentos: ${doc.chunk_count}</span>
              <span>Motor: ${escapeHtml(doc.embedding_model || "lexical")}</span>
              <span>Tamaño: ${kb} KB</span>
            </div>
          </div>
          <button class="btn-danger btn-sm">Eliminar</button>
        `;
        card.querySelector("button").addEventListener("click", async () => {
          try {
            await apiJson(`/api/docs/${doc.id}?delete_file=true`, { method: "DELETE" });
            await loadDocuments();
            showToast(`Documento '${doc.filename}' eliminado.`);
          } catch (err) {
            showToast(`Error eliminando: ${err.message}`, true);
          }
        });
        list.appendChild(card);
      }
    } catch (err) {
      showToast(`Error listando documentos: ${err.message}`, true);
    }
  }

  async function uploadDocumentFile(file) {
    if (!file) return;
    const banner = $("docs-status-banner");
    banner.classList.remove("hidden");
    banner.textContent = `Indexando '${file.name}'...`;
    try {
      const fd = new FormData();
      fd.append("file", file);
      const data = await apiJson("/api/docs/upload", { method: "POST", body: fd });
      banner.textContent = `Documento '${data.document.filename}' indexado (${data.document.chunk_count} fragmentos, motor: ${data.document.embedding_model}).`;
      await loadDocuments();
    } catch (err) {
      banner.textContent = `Error: ${err.message}`;
      showToast(err.message, true);
    }
  }

  async function reindexDocuments() {
    const banner = $("docs-status-banner");
    banner.classList.remove("hidden");
    banner.textContent = "Escaneando e indexando ./docs/...";
    try {
      const res = await apiJson("/api/docs/reindex", { method: "POST" });
      banner.textContent = `Reindexado completado: ${res.indexed_count} documento(s) indexados, ${res.removed_stale} obsoletos limpiados.`;
      await loadDocuments();
    } catch (err) {
      banner.textContent = `Error reindexando: ${err.message}`;
      showToast(err.message, true);
    }
  }

  async function calculateNetwork(ev) {
    ev.preventDefault();
    const cidr = $("net-cidr").value.trim();
    const netmask = $("net-mask").value.trim() || null;
    const splitVal = $("net-split-prefix").value.trim();
    const numVal = $("net-num-subnets").value.trim();

    try {
      const data = await apiJson("/api/network/calculate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          cidr,
          netmask,
          split_prefix: splitVal ? Number(splitVal) : null,
          num_subnets: numVal ? Number(numVal) : null,
        }),
      });
      state.lastNetworkCalc = data;
      renderNetworkResults(data);
      $("btn-send-network-chat").classList.remove("hidden");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderNetworkResults(d) {
    const box = $("network-results");
    box.classList.remove("hidden");

    const subnetsHtml =
      d.subnets && d.subnets.length > 0
        ? `
      <div class="panel-card">
        <div class="panel-card-header">
          <h3>Subredes generadas</h3>
          <span class="count-pill">${escapeHtml(d.subnets_note)}</span>
        </div>
        <div class="md-body" style="overflow-x:auto;">
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>Red CIDR</th>
                <th>Máscara</th>
                <th>Rango útil</th>
                <th>Broadcast</th>
                <th>Hosts</th>
              </tr>
            </thead>
            <tbody>
              ${d.subnets
                .map(
                  (s, i) => `
                <tr>
                  <td>${i + 1}</td>
                  <td><code>${escapeHtml(s.cidr)}</code></td>
                  <td><code>${escapeHtml(s.netmask)}</code></td>
                  <td><code>${escapeHtml(s.first_host)} – ${escapeHtml(s.last_host)}</code></td>
                  <td><code>${escapeHtml(s.broadcast_address)}</code></td>
                  <td>${s.usable_hosts}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>`
        : "";

    box.innerHTML = `
      <div class="panel-card">
        <h3>Resultado exacto para <code class="mono">${escapeHtml(d.network_cidr)}</code></h3>
        <div class="net-kv-grid">
          <div class="net-kv"><span>Dirección de Red</span><strong>${escapeHtml(d.network_address)}/${d.prefix_length}</strong></div>
          <div class="net-kv"><span>Broadcast</span><strong>${escapeHtml(d.broadcast_address)}</strong></div>
          <div class="net-kv"><span>Máscara / Wildcard</span><strong>${escapeHtml(d.netmask)} / ${escapeHtml(d.wildcard_mask)}</strong></div>
          <div class="net-kv"><span>Rango de Hosts Útiles</span><strong>${escapeHtml(d.first_host)} – ${escapeHtml(d.last_host)}</strong></div>
          <div class="net-kv"><span>Hosts Útiles / Totales</span><strong>${d.usable_hosts} / ${d.total_addresses}</strong></div>
          <div class="net-kv"><span>Clase / Ámbito</span><strong>${escapeHtml(d.ip_class)} · ${d.is_private ? "Privada" : "Pública"}</strong></div>
        </div>
        <div class="net-kv-grid" style="grid-template-columns:1fr 1fr;">
          <div class="net-kv"><span>IP en binario</span><strong>${escapeHtml(d.binary_ip)}</strong></div>
          <div class="net-kv"><span>Máscara en binario</span><strong>${escapeHtml(d.binary_netmask)}</strong></div>
        </div>
        <div class="net-kv-grid" style="grid-template-columns:1fr 1fr;">
          <div class="net-kv"><span>Cisco IOS (Interfaz / OSPF)</span><strong>${escapeHtml(d.cisco_interface_cmd)} | ${escapeHtml(d.cisco_ospf_cmd)}</strong></div>
          <div class="net-kv"><span>ACL Wildcard / Debian Netplan</span><strong>${escapeHtml(d.cisco_wildcard_acl)} | ${escapeHtml(d.debian_netplan_cidr)}</strong></div>
        </div>
      </div>
      ${subnetsHtml}
    `;
  }

  function requestCommandConfirmation(command) {
    const clean = (command || "").trim();
    if (!clean) {
      showToast("Introduce un comando válido.", true);
      return;
    }
    state.pendingExecCommand = clean;
    $("modal-exec-command").textContent = clean;
    $("modal-confirm-exec").classList.remove("hidden");
  }

  async function executeConfirmedCommand() {
    const cmd = state.pendingExecCommand;
    $("modal-confirm-exec").classList.add("hidden");
    if (!cmd) return;

    try {
      const res = await apiJson("/api/sysadmin/execute", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ command: cmd, confirmed: true }),
      });
      showConsoleResult(res);
      switchView("console");
    } catch (err) {
      showToast(`Error ejecutando comando: ${err.message}`, true);
    }
  }

  async function runDiagnostic(kind) {
    try {
      const res = await apiJson("/api/sysadmin/diagnostic", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind }),
      });
      showConsoleResult(res);
    } catch (err) {
      showToast(`Error en diagnóstico: ${err.message}`, true);
    }
  }

  function showConsoleResult(res) {
    state.lastConsoleOutput = res;
    $("console-last-cmd").textContent = `$ ${res.command}`;
    const badge = $("console-exit-badge");
    badge.textContent = `Exit ${res.returncode}`;
    badge.className = `status-pill ${res.returncode === 0 ? "online" : "offline"}`;
    $("console-duration").textContent = `${res.duration_ms} ms`;

    const combined = [
      res.stdout ? res.stdout.trimEnd() : "",
      res.stderr ? `\n[STDERR]\n${res.stderr.trimEnd()}` : "",
    ]
      .filter(Boolean)
      .join("\n");

    $("console-stdout").textContent = combined || "(El comando finalizó sin salida en pantalla)";
    $("btn-analyze-console").classList.remove("hidden");
  }

  function analyzeLastConsoleInChat() {
    if (!state.lastConsoleOutput) return;
    const r = state.lastConsoleOutput;
    const prompt = [
      `Analiza esta salida ejecutada en Debian (código de salida ${r.returncode}):`,
      `Comando: \`${r.command}\``,
      "```text",
      (r.stdout || r.stderr || "(sin salida)").slice(0, 3500),
      "```",
      "Indica si hay errores, qué significan y qué pasos recomiendas.",
    ].join("\n");

    state.selectedMode = "sysadmin";
    $("select-mode").value = "sysadmin";
    $("topbar-mode-badge").textContent = MODE_LABELS.sysadmin;
    switchView("chat");
    sendChatMessage(prompt);
  }

  // -------------------------------------------------------------------------
  // Voz (STT y TTS)
  // -------------------------------------------------------------------------

  async function initVoiceCapabilities() {
    try {
      state.voiceCaps = await apiJson("/api/voice/capabilities");
      const sttLabel = state.voiceCaps.stt_backend === "faster-whisper" ? "Whisper" : "WebSpeech";
      const ttsLabel = state.voiceCaps.tts_backend === "piper-tts" ? "Piper" : "WebSpeech";
      $("topbar-voice-status").textContent = `${sttLabel}/${ttsLabel}`;
    } catch (_) {}
  }

  function cleanTextForSpeech(md) {
    return String(md || "")
      .replace(/```[\s\S]*?```/g, " bloque de código omitido. ")
      .replace(/`([^`]+)`/g, "$1")
      .replace(/[#*_>\[\]]/g, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function stopSpeaking() {
    if (state.activeAudio) {
      try { state.activeAudio.pause(); } catch (_) {}
      state.activeAudio = null;
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }

  async function speakText(markdownText) {
    const plain = cleanTextForSpeech(markdownText);
    if (!plain) return;

    stopSpeaking();

    if (state.voiceCaps.tts_backend === "piper-tts") {
      try {
        const resp = await fetch("/api/voice/tts", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: plain.slice(0, 2000) }),
        });
        if (resp.ok) {
          const blob = await resp.blob();
          const url = URL.createObjectURL(blob);
          const audio = new Audio(url);
          state.activeAudio = audio;
          await new Promise((resolve) => {
            audio.onended = () => {
              URL.revokeObjectURL(url);
              state.activeAudio = null;
              resolve();
            };
            audio.onerror = () => resolve();
            audio.play().catch(() => resolve());
          });
          return;
        }
      } catch (_) {}
    }

    if (!("speechSynthesis" in window)) {
      showToast("Este navegador no soporta síntesis de voz.", true);
      return;
    }

    await new Promise((resolve) => {
      const utter = new SpeechSynthesisUtterance(plain.slice(0, 2500));
      utter.lang = "es-ES";
      utter.rate = 1.03;
      utter.onend = () => resolve();
      utter.onerror = () => resolve();
      window.speechSynthesis.speak(utter);
    });
  }

  async function toggleMicRecording() {
    const micBtn = $("btn-mic");
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;

    if (SpeechRec) {
      if (state.isRecording && state.recognition) {
        state.recognition.stop();
        return;
      }
      const rec = new SpeechRec();
      rec.lang = "es-ES";
      rec.interimResults = false;
      rec.maxAlternatives = 1;
      state.recognition = rec;
      state.isRecording = true;
      micBtn.classList.add("recording");

      rec.onresult = (event) => {
        const transcript = event.results?.[0]?.[0]?.transcript || "";
        if (transcript) {
          const input = $("chat-input");
          input.value = (input.value ? `${input.value} ` : "") + transcript;
          autoResizeTextarea();
        }
      };
      rec.onerror = (event) => {
        showToast(`Error de dictado: ${event.error}`, true);
      };
      rec.onend = () => {
        state.isRecording = false;
        micBtn.classList.remove("recording");
      };
      rec.start();
      return;
    }

    if (state.voiceCaps.stt_backend !== "faster-whisper" || !navigator.mediaDevices?.getUserMedia) {
      showToast("Dictado no disponible en este navegador (usa Chrome/Edge o instala faster-whisper).", true);
      return;
    }

    if (state.isRecording && state.mediaRecorder) {
      state.mediaRecorder.stop();
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      state.recordedChunks = [];
      state.mediaRecorder = mr;
      state.isRecording = true;
      micBtn.classList.add("recording");

      mr.ondataavailable = (e) => {
        if (e.data.size > 0) state.recordedChunks.push(e.data);
      };
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        state.isRecording = false;
        micBtn.classList.remove("recording");
        const blob = new Blob(state.recordedChunks, { type: "audio/webm" });
        const fd = new FormData();
        fd.append("audio", blob, "dictado.webm");
        try {
          const res = await apiJson("/api/voice/stt", { method: "POST", body: fd });
          if (res.text) {
            const input = $("chat-input");
            input.value = (input.value ? `${input.value} ` : "") + res.text;
            autoResizeTextarea();
          }
        } catch (err) {
          showToast(`Error transcribiendo audio: ${err.message}`, true);
        }
      };
      mr.start();
    } catch (err) {
      showToast(`No se pudo acceder al micrófono: ${err.message}`, true);
    }
  }

  // -------------------------------------------------------------------------
  // Inicialización y Eventos
  // -------------------------------------------------------------------------

  function autoResizeTextarea() {
    const el = $("chat-input");
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }

  function bindEvents() {
    $("btn-collapse-sidebar").addEventListener("click", () => {
      $("app").classList.add("sidebar-collapsed");
    });
    $("btn-expand-sidebar").addEventListener("click", () => {
      $("app").classList.remove("sidebar-collapsed");
    });

    document.querySelectorAll(".nav-tab").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    $("btn-new-chat").addEventListener("click", startNewChat);
    $("topbar-title").addEventListener("dblclick", renameCurrentSession);

    $("select-model").addEventListener("change", (ev) => {
      state.selectedModel = ev.target.value;
      localStorage.setItem("nexora_model", state.selectedModel);
      updateModelBadges();
    });
    $("btn-refresh-models").addEventListener("click", loadModels);

    $("select-mode").value = state.selectedMode;
    $("topbar-mode-badge").textContent = MODE_LABELS[state.selectedMode] || "General";
    $("select-mode").addEventListener("change", (ev) => {
      state.selectedMode = ev.target.value;
      localStorage.setItem("nexora_mode", state.selectedMode);
      $("topbar-mode-badge").textContent = MODE_LABELS[state.selectedMode] || "General";
    });

    $("toggle-auto-tts").checked = state.autoSpeak;
    $("toggle-auto-tts").addEventListener("change", (ev) => {
      state.autoSpeak = ev.target.checked;
      localStorage.setItem("nexora_auto_tts", String(state.autoSpeak));
    });

    $("input-search-sessions").addEventListener("input", (ev) => {
      loadSessions(ev.target.value);
    });

    document.querySelectorAll(".prompt-card").forEach((card) => {
      card.addEventListener("click", () => {
        const mode = card.dataset.mode || "general";
        const prompt = card.dataset.prompt || "";
        state.selectedMode = mode;
        $("select-mode").value = mode;
        $("topbar-mode-badge").textContent = MODE_LABELS[mode];
        sendChatMessage(prompt);
      });
    });

    const chatInput = $("chat-input");
    chatInput.addEventListener("input", autoResizeTextarea);
    chatInput.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey) {
        ev.preventDefault();
        sendChatMessage();
      }
    });
    $("btn-send").addEventListener("click", () => sendChatMessage());
    $("btn-stop").addEventListener("click", () => {
      if (state.streamAbort) state.streamAbort.abort();
    });

    $("btn-attach-media").addEventListener("click", () => $("file-media-input").click());
    $("file-media-input").addEventListener("change", (ev) => {
      handleMediaFiles(ev.target.files);
      ev.target.value = "";
    });
    $("btn-capture-screen-chat").addEventListener("click", captureSingleScreenForChat);

    const composerPill = document.querySelector(".composer-pill");
    ["dragenter", "dragover"].forEach((evtName) => {
      composerPill.addEventListener(evtName, (ev) => {
        ev.preventDefault();
        composerPill.classList.add("drag-over");
      });
    });
    ["dragleave", "drop"].forEach((evtName) => {
      composerPill.addEventListener(evtName, (ev) => {
        ev.preventDefault();
        composerPill.classList.remove("drag-over");
      });
    });
    composerPill.addEventListener("drop", (ev) => {
      if (ev.dataTransfer?.files?.length) {
        handleMediaFiles(ev.dataTransfer.files);
      }
    });

    $("messages-container").addEventListener("click", async (ev) => {
      const copyBtn = ev.target.closest(".copy-code-btn");
      if (copyBtn) {
        const code = decodeURIComponent(copyBtn.dataset.code || "");
        try {
          await navigator.clipboard.writeText(code);
          copyBtn.textContent = "Copiado ✓";
          setTimeout(() => (copyBtn.textContent = "Copiar"), 1500);
        } catch (_) {
          showToast("No se pudo copiar al portapapeles.", true);
        }
        return;
      }

      const runBtn = ev.target.closest(".run-code-btn");
      if (runBtn) {
        const cmd = decodeURIComponent(runBtn.dataset.code || "");
        requestCommandConfirmation(cmd);
      }
    });

    $("btn-mic").addEventListener("click", toggleMicRecording);

    // Eventos del Modo Live
    $("btn-open-live-hud").addEventListener("click", openLiveHud);
    $("btn-welcome-live").addEventListener("click", openLiveHud);
    $("btn-close-live-hud").addEventListener("click", closeLiveHud);
    $("btn-live-talk").addEventListener("click", startLiveVoice);
    $("btn-live-share-screen").addEventListener("click", startLiveScreenShare);
    $("btn-live-stop-screen").addEventListener("click", stopLiveScreenShare);
    $("btn-live-desktop-snap").addEventListener("click", captureLiveDesktopFallback);
    $("btn-live-observe-now").addEventListener("click", () => runLiveTurn("", true));
    $("btn-live-mute-tts").addEventListener("click", () => {
      stopSpeaking();
      if (state.livePhase === "speaking") setLivePhase("idle");
    });
    $("btn-pull-vision-fast").addEventListener("click", () => pullVisionModel("qwen2.5vl:3b"));
    $("btn-live-send-text").addEventListener("click", () => {
      const txt = $("live-text-input").value.trim();
      if (!txt) return;
      $("live-text-input").value = "";
      runLiveTurn(txt, false);
    });
    $("live-text-input").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        const txt = $("live-text-input").value.trim();
        if (!txt) return;
        $("live-text-input").value = "";
        runLiveTurn(txt, false);
      }
    });

    // Documentos RAG
    $("btn-upload-doc").addEventListener("click", () => $("file-doc-input").click());
    $("file-doc-input").addEventListener("change", (ev) => {
      if (ev.target.files?.[0]) uploadDocumentFile(ev.target.files[0]);
      ev.target.value = "";
    });
    $("btn-reindex-docs").addEventListener("click", reindexDocuments);

    // Memoria
    $("btn-save-profile").addEventListener("click", saveProfileForm);
    $("btn-save-feedback").addEventListener("click", saveCorrectionFeedback);

    // Redes ASIR
    $("network-form").addEventListener("submit", calculateNetwork);
    $("btn-send-network-chat").addEventListener("click", () => {
      if (!state.lastNetworkCalc) return;
      const d = state.lastNetworkCalc;
      const msg = `Tengo esta red verificada: ${d.network_cidr} (Máscara ${d.netmask}, Wildcard ${d.wildcard_mask}, Rango útil ${d.first_host}–${d.last_host}, Broadcast ${d.broadcast_address}). Ayúdame a configurarla en Cisco IOS / Debian.`;
      state.selectedMode = "redes";
      $("select-mode").value = "redes";
      $("topbar-mode-badge").textContent = MODE_LABELS.redes;
      switchView("chat");
      $("chat-input").value = msg;
      autoResizeTextarea();
      $("chat-input").focus();
    });

    // Consola Debian
    document.querySelectorAll(".diag-btn").forEach((btn) => {
      btn.addEventListener("click", () => runDiagnostic(btn.dataset.diag));
    });
    $("btn-console-run").addEventListener("click", () => {
      requestCommandConfirmation($("console-cmd-input").value);
    });
    $("console-cmd-input").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        requestCommandConfirmation($("console-cmd-input").value);
      }
    });
    $("btn-confirm-exec-go").addEventListener("click", executeConfirmedCommand);
    $("btn-analyze-console").addEventListener("click", analyzeLastConsoleInChat);

    // Modales y Escape
    document.querySelectorAll(".modal-close").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetId = btn.dataset.close;
        if (targetId) $(targetId).classList.add("hidden");
      });
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        $("modal-confirm-exec").classList.add("hidden");
        $("modal-feedback").classList.add("hidden");
        if (state.liveOpen) closeLiveHud();
      }
    });
  }

  async function init() {
    bindEvents();
    await Promise.all([loadModels(), loadSessions(), refreshTelemetry(), initVoiceCapabilities()]);
    setInterval(refreshTelemetry, 5000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
