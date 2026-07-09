(() => {
  const messagesEl = document.getElementById("messages");
  const approvalsEl = document.getElementById("approvals");
  const form = document.getElementById("chat-form");
  const input = document.getElementById("message-input");
  const btnSend = document.getElementById("btn-send");
  const btnNew = document.getElementById("btn-new");
  const sessionList = document.getElementById("session-list");
  const chatTitle = document.getElementById("chat-title");

  let sessionId = localStorage.getItem("alegra_cofounder_session") || null;
  let busy = false;

  function escapeHtml(text) {
    return String(text)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");
  }

  function addBubble(role, content) {
    const div = document.createElement("div");
    div.className = `bubble ${role}`;
    const label = role === "user" ? "Tú" : role === "assistant" ? "Cofounder" : "Sistema";
    div.innerHTML = `<span class="meta">${label}</span>${escapeHtml(content)}`;
    messagesEl.appendChild(div);
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  function setBusy(state) {
    busy = state;
    btnSend.disabled = state;
    input.disabled = state;
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || data.error || `Error HTTP ${res.status}`);
    }
    return data;
  }

  function renderApprovals(items) {
    if (!items || !items.length) {
      approvalsEl.classList.add("hidden");
      approvalsEl.innerHTML = "";
      return;
    }
    approvalsEl.classList.remove("hidden");
    approvalsEl.innerHTML = items
      .map(
        (a) => `
      <div class="approval-card" data-id="${a.id}">
        <div>
          <strong>Acción pendiente</strong>
          <p>${escapeHtml(a.summary || a.action_type)}</p>
        </div>
        <div class="approval-actions">
          <button class="btn btn-approve" data-approve="true">Aprobar</button>
          <button class="btn btn-reject" data-approve="false">Rechazar</button>
        </div>
      </div>`
      )
      .join("");
  }

  approvalsEl.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("button[data-approve]");
    if (!btn) return;
    const card = btn.closest(".approval-card");
    const id = card?.dataset.id;
    if (!id || busy) return;
    const approve = btn.dataset.approve === "true";
    setBusy(true);
    try {
      const result = await api(`/api/actions/${id}/resolve`, {
        method: "POST",
        body: JSON.stringify({ approve }),
      });
      if (result.status === "executed") {
        addBubble("system", `Ejecutado en Alegra: ${result.summary}`);
      } else if (result.status === "rejected") {
        addBubble("system", `Rechazado: ${result.summary}`);
      } else {
        addBubble("system", `Resultado: ${result.error || result.status}`);
      }
      await refreshPending();
    } catch (err) {
      addBubble("system", err.message);
    } finally {
      setBusy(false);
    }
  });

  async function refreshPending() {
    if (!sessionId) {
      renderApprovals([]);
      return;
    }
    try {
      const items = await api(`/api/sessions/${sessionId}/pending`);
      renderApprovals(items);
    } catch {
      renderApprovals([]);
    }
  }

  async function loadSessions() {
    try {
      const sessions = await api("/api/sessions");
      sessionList.innerHTML = sessions
        .map(
          (s) => `
        <li>
          <button type="button" data-id="${s.id}" class="${s.id === sessionId ? "active" : ""}">
            ${escapeHtml(s.title || "Conversación")}
          </button>
        </li>`
        )
        .join("");
    } catch {
      sessionList.innerHTML = "";
    }
  }

  async function loadMessages() {
    messagesEl.innerHTML = "";
    if (!sessionId) {
      addBubble(
        "assistant",
        "Hola. Soy tu Cofounder de Alegra para Colombia.\nPuedo consultar cartera, ventas, stock y clientes. Si proponemos crear una factura o un pago, te pediré confirmación antes de escribir en Alegra."
      );
      return;
    }
    const rows = await api(`/api/sessions/${sessionId}/messages`);
    if (!rows.length) {
      addBubble(
        "assistant",
        "Conversación lista. Pregúntame por cartera vencida, briefing o stock bajo."
      );
    } else {
      rows.forEach((m) => addBubble(m.role, m.content));
    }
    await refreshPending();
  }

  sessionList.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("button[data-id]");
    if (!btn || busy) return;
    sessionId = btn.dataset.id;
    localStorage.setItem("alegra_cofounder_session", sessionId);
    chatTitle.textContent = btn.textContent.trim();
    await loadMessages();
    await loadSessions();
  });

  btnNew.addEventListener("click", async () => {
    if (busy) return;
    const s = await api("/api/sessions", { method: "POST", body: "{}" });
    sessionId = s.id;
    localStorage.setItem("alegra_cofounder_session", sessionId);
    chatTitle.textContent = "Nueva conversación";
    await loadMessages();
    await loadSessions();
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      input.value = chip.dataset.prompt || "";
      input.focus();
    });
  });

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const message = input.value.trim();
    if (!message || busy) return;
    addBubble("user", message);
    input.value = "";
    setBusy(true);
    const typing = document.createElement("div");
    typing.className = "typing";
    typing.textContent = "Pensando y consultando Alegra…";
    messagesEl.appendChild(typing);
    messagesEl.scrollTop = messagesEl.scrollHeight;

    try {
      const data = await api("/api/chat", {
        method: "POST",
        body: JSON.stringify({ message, session_id: sessionId }),
      });
      sessionId = data.session_id;
      localStorage.setItem("alegra_cofounder_session", sessionId);
      typing.remove();
      addBubble("assistant", data.reply);
      renderApprovals(data.pending_actions || []);
      await loadSessions();
    } catch (err) {
      typing.remove();
      addBubble("system", err.message);
    } finally {
      setBusy(false);
      input.focus();
    }
  });

  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey) {
      ev.preventDefault();
      form.requestSubmit();
    }
  });

  // boot
  (async () => {
    if (!window.APP_BOOT?.openaiOk || !window.APP_BOOT?.alegraOk) {
      addBubble(
        "system",
        "Faltan credenciales del servidor. Configúralas solo en variables de entorno (nunca en el frontend ni en el repo)."
      );
    }
    if (sessionId) {
      try {
        await loadMessages();
      } catch {
        sessionId = null;
        localStorage.removeItem("alegra_cofounder_session");
        await loadMessages();
      }
    } else {
      await loadMessages();
    }
    await loadSessions();
  })();
})();
