(() => {
  const form = document.querySelector("#query-form");
  const queryInput = document.querySelector("#query-input");
  const submitButton = document.querySelector("#submit-button");
  const buttonLabel = document.querySelector("#button-label");
  const stopButton = document.querySelector("#stop-button");
  // The "+" menu contains per-message assistant controls. Preferences are remembered in this browser.
  // Deep research always enables extended thinking for that request, without overwriting the user's own Think preference.
  const toolsButton = document.querySelector("#tools-button");
  const toolsMenu = document.querySelector("#tools-menu");
  const thinkToggle = document.querySelector("#think-toggle");
  const deepToggle = document.querySelector("#deep-toggle");
  const deepPill = document.querySelector("#deep-pill");
  let thinkMode = false;
  let deepMode = false;
  try {
    thinkMode = window.localStorage.getItem("research-agent-think-mode") === "1";
    deepMode = window.localStorage.getItem("research-agent-deep-mode") === "1";
  } catch { /* storage may be blocked */ }
  const setMenuToggle = (element, enabled) => {
    if (!element) return;
    element.setAttribute("aria-checked", enabled ? "true" : "false");
    element.classList.toggle("is-on", enabled);
  };
  const effectiveThinkMode = () => thinkMode || deepMode;
  const renderToolToggles = () => {
    setMenuToggle(thinkToggle, effectiveThinkMode());
    setMenuToggle(deepToggle, deepMode);
    if (thinkToggle) {
      thinkToggle.disabled = deepMode || isStreaming;
      thinkToggle.title = deepMode ? "Extended thinking is automatically on during Deep research" : "Toggle extended thinking";
    }
    if (deepToggle) deepToggle.disabled = isStreaming;
    if (deepPill) deepPill.hidden = !deepMode;
    if (toolsButton) toolsButton.classList.toggle("has-active", effectiveThinkMode());
  };
  const setToolsMenuOpen = (open) => {
    if (!toolsButton || !toolsMenu) return;
    toolsMenu.hidden = !open;
    toolsButton.setAttribute("aria-expanded", open ? "true" : "false");
  };
  const toolsMenuIsOpen = () => Boolean(toolsMenu && !toolsMenu.hidden);
  const messagesElement = document.querySelector("#messages");
  const emptyState = document.querySelector("#empty-state");
  const historyList = document.querySelector("#history-list");
  const historyEmpty = document.querySelector("#history-empty");
  const appShell = document.querySelector("#app-shell");
  const sidebarToggle = document.querySelector("#sidebar-toggle");
  const sidebarBackdrop = document.querySelector("#sidebar-backdrop");
  const newChatButton = document.querySelector("#new-chat-button");
  const newChatTopButton = document.querySelector("#new-chat-top"); // removed from header; sidebar button is used
  const conversationTitle = document.querySelector("#conversation-title");
  const conversationUsageSummary = document.querySelector("#conversation-usage-summary");
  const assistantDisplayName = document.querySelector(".brand-name")?.textContent?.trim() || "Assistant";
  const examples = document.querySelector("#examples");
  const errorPanel = document.querySelector("#error-panel");
  const errorMessage = document.querySelector("#error-message");
  const dismissErrorButton = document.querySelector("#dismiss-error");
  const appMenu = document.querySelector("#app-menu");
  const currentConversationStorageKey = "researchAgent.currentConversationId";
  const sidebarStorageKey = "researchAgent.sidebarCollapsed";
  const themeStorageKey = "researchAgent.theme";
  // Access tokens live only in memory. The long-lived refresh token is an HttpOnly cookie.
  const legacyAccessTokenStorageKey = "researchAgent.accessToken";
  const accountEmailStorageKey = "researchAgent.accountEmail";
  const lastAccountEmailStorageKey = "researchAgent.lastAccountEmail";
  const toastRegion = document.querySelector("#toast-region");
  const sessionRestoreScreen = document.querySelector("#session-restore-screen");
  const sessionRestoreTitle = sessionRestoreScreen?.querySelector(".session-restore-title");
  const sessionRestoreCopy = sessionRestoreScreen?.querySelector(".session-restore-copy");
  const sessionRestoreSpinner = sessionRestoreScreen?.querySelector(".session-restore-spinner");
  const sessionRestoreRetry = document.querySelector("#session-restore-retry");
  const authScreen = document.querySelector("#auth-screen");
  const authForm = document.querySelector("#auth-form");
  const authEmail = document.querySelector("#auth-email");
  const authPassword = document.querySelector("#auth-password");
  const authPasswordToggle = document.querySelector("#auth-password-toggle");
  const authPasswordHint = document.querySelector("#auth-password-hint");
  const authTitle = document.querySelector("#auth-title");
  const authDescription = document.querySelector("#auth-description");
  const authMessage = document.querySelector("#auth-message");
  const authSubmit = document.querySelector("#auth-submit");
  const authToggle = document.querySelector("#auth-toggle");
  const authSwitchCopy = document.querySelector("#auth-switch-copy");
  const accountEmail = document.querySelector("#account-email");
  const logoutButton = document.querySelector("#logout-button");
  const accountAvatar = document.querySelector("#account-avatar");
  const accountPopoverEmail = document.querySelector("#account-popover-email");
  const keysDialog = document.querySelector("#keys-dialog");
  const artifactDialog = document.querySelector("#artifact-dialog");
  const artifactDialogTitle = document.querySelector("#artifact-dialog-title");
  const artifactDialogMeta = document.querySelector("#artifact-dialog-meta");
  const artifactPreview = document.querySelector("#artifact-preview");
  const artifactDialogDownload = document.querySelector("#artifact-dialog-download");
  const artifactDialogClose = document.querySelector("#artifact-dialog-close");
  const fileDeleteDialog = document.querySelector("#file-delete-dialog");
  const fileDeleteName = document.querySelector("#file-delete-name");
  const fileDeleteCancel = document.querySelector("#file-delete-cancel");
  const fileDeleteConfirm = document.querySelector("#file-delete-confirm");
  let activeArtifact = null;
  let activePreviewUrl = null;
  const keysList = document.querySelector("#keys-list");
  const keysMessage = document.querySelector("#keys-message");
  const keysFallback = document.querySelector("#keys-fallback");
  const filesBackButton = document.querySelector("#files-back");
  const filesList = document.querySelector("#files-list");
  const filesEmpty = document.querySelector("#files-empty");
  const sidebarTitle = document.querySelector("#sidebar-title");
  const workspace = document.querySelector("#workspace");
  const contentSidebar = document.querySelector("#content-sidebar");
  const contentPanelBackdrop = document.querySelector("#content-panel-backdrop");
  const contentSidebarSubtitle = document.querySelector("#content-sidebar-subtitle");
  const contentFileTotal = document.querySelector("#content-file-total");
  const conversationFilesToggle = document.querySelector("#conversation-files-toggle");
  const conversationFilesCount = document.querySelector("#conversation-files-count");
  const editContext = document.querySelector("#edit-context");
  const cancelEditButton = document.querySelector("#cancel-edit-button");
  const reportCanvas = document.querySelector("#report-canvas");
  const canvasEditor = document.querySelector("#canvas-markdown-editor");
  const canvasPreview = document.querySelector("#canvas-markdown-preview");
  const canvasEditMode = document.querySelector("#canvas-edit-mode");
  const canvasPreviewMode = document.querySelector("#canvas-preview-mode");
  const canvasSaveButton = document.querySelector("#canvas-save-button");
  const canvasStatus = document.querySelector("#canvas-status");
  const canvasDownloadPdf = document.querySelector("#canvas-download-pdf");
  const canvasDownloadDocx = document.querySelector("#canvas-download-docx");
  let filesViewOpen = false;
  let workspaceFileCount = 0;   // files the assistant created in this chat (listed by workspace.js)
  let lastExportFiles = [];
  let contentPanelMode = "files";
  let activeCanvasArticle = null;
  let pendingEdit = null;

  let authMode = "login";
  let accessToken = null;
  let refreshPromise = null;
  let lastRefreshFailure = null;
  let lastRefreshRetryAfterSeconds = 0;
  let sessionRestoreRetryTimer = null;
  let currentConversationId = localStorage.getItem(currentConversationStorageKey);
  let isStreaming = false;
  let activeController = null;
  let stoppedByUser = false;

  function showToast(message, kind = "info", duration = 4200) {
    if (!toastRegion || !message) return;
    const toast = document.createElement("div");
    toast.className = `app-toast app-toast-${kind}`;
    const symbol = document.createElement("span");
    symbol.className = "app-toast-symbol";
    symbol.setAttribute("aria-hidden", "true");
    symbol.textContent = kind === "success" ? "✓" : kind === "error" ? "!" : "i";
    const copy = document.createElement("span");
    copy.className = "app-toast-copy";
    copy.textContent = message;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "app-toast-close";
    close.setAttribute("aria-label", "Dismiss notification");
    close.textContent = "×";
    close.addEventListener("click", () => toast.remove());
    toast.append(symbol, copy, close);
    toastRegion.append(toast);
    window.setTimeout(() => toast.remove(), duration);
  }

  async function refreshAccessToken() {
    if (refreshPromise) return refreshPromise;
    refreshPromise = (async () => {
      const refreshOnce = async () => {
        try {
          const response = await fetch("/api/v1/auth/refresh", {
            method: "POST",
            headers: { Accept: "application/json" },
            credentials: "same-origin",
            cache: "no-store",
          });
          const payload = await response.json().catch(() => ({}));
          if (!response.ok || !payload.access_token) {
            if (response.status === 429) {
              // A rate limit is temporary; it does not mean the persistent login session expired.
              lastRefreshFailure = "rate-limited";
              const retryAfter = Number.parseInt(response.headers.get("Retry-After") || "", 10);
              lastRefreshRetryAfterSeconds = Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : 5;
              return null;
            }
            lastRefreshFailure = response.status >= 500 ? "service" : "expired";
            return response.status >= 500 ? null : false;
          }
          accessToken = payload.access_token;
          const email = payload.user?.email || localStorage.getItem(lastAccountEmailStorageKey) || "";
          if (email) {
            localStorage.setItem(accountEmailStorageKey, email);
            localStorage.setItem(lastAccountEmailStorageKey, email);
          }
          lastRefreshFailure = null;
          lastRefreshRetryAfterSeconds = 0;
          return true;
        } catch {
          lastRefreshFailure = "network";
          return null;
        }
      };
      // Serialize refreshes across browser tabs so two tabs cannot rotate the same cookie at once.
      if (navigator.locks?.request) {
        return navigator.locks.request("research-agent-auth-refresh", refreshOnce);
      }
      return refreshOnce();
    })().finally(() => { refreshPromise = null; });
    return refreshPromise;
  }

  async function apiFetch(url, options = {}) {
    const makeRequest = () => {
      const headers = new Headers(options.headers || {});
      if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
      return fetch(url, { ...options, headers, credentials: options.credentials || "same-origin" });
    };
    let response = await makeRequest();
    const isAuthEndpoint = String(url).startsWith("/api/v1/auth/");
    if (response.status !== 401 || isAuthEndpoint) return response;

    const refreshed = await refreshAccessToken();
    if (refreshed === true) {
      response = await makeRequest();
      if (response.status !== 401) return response;
    } else if (refreshed === null) {
      return new Response(JSON.stringify({
        detail: lastRefreshFailure === "network"
          ? "We couldn't reach the session service. Check your connection and try again."
          : lastRefreshFailure === "rate-limited"
            ? `Session verification is temporarily rate-limited. Try again in ${lastRefreshRetryAfterSeconds || 5} seconds.`
            : "The session service is temporarily unavailable. Your sign-in has not been cleared; please try again shortly.",
      }), { status: 503, headers: { "Content-Type": "application/json" } });
    }

    showAuthScreen("Your session has expired. Please sign in again to continue. Your saved conversations and files are safe.");
    return response;
  }

  function showAuthScreen(message = "", options = {}) {
    const { forgetIdentity = false, clearConversation = false } = options;
    if (activeController) {
      stoppedByUser = true;
      activeController.abort();
      activeController = null;
    }
    accessToken = null;
    if (sessionRestoreRetryTimer) {
      window.clearInterval(sessionRestoreRetryTimer);
      sessionRestoreRetryTimer = null;
    }
    if (sessionRestoreRetry) sessionRestoreRetry.hidden = true;
    sessionStorage.removeItem(legacyAccessTokenStorageKey);
    // Older builds kept the email in sessionStorage; migrate it as a non-secret convenience only.
    const oldEmail = sessionStorage.getItem("researchAgent.accountEmail");
    if (oldEmail && !localStorage.getItem(lastAccountEmailStorageKey)) {
      localStorage.setItem(lastAccountEmailStorageKey, oldEmail);
    }
    sessionStorage.removeItem("researchAgent.accountEmail");
    if (forgetIdentity) localStorage.removeItem(accountEmailStorageKey);
    if (clearConversation) {
      currentConversationId = null;
      localStorage.removeItem(currentConversationStorageKey);
    } else {
      currentConversationId = localStorage.getItem(currentConversationStorageKey);
    }
    clearMessages();
    historyList.replaceChildren();
    historyEmpty.hidden = false;
    historyEmpty.textContent = "Your conversations will appear here.";
    conversationTitle.textContent = "New chat";
    renderChatUsageSummary(null);
    clearError();
    setAuthMode("login");
    if (sessionRestoreScreen) sessionRestoreScreen.hidden = true;
    authScreen.hidden = false;
    appShell.hidden = true;
    setAccountDisplay("");
    renderFiles([]);
    window.WorkspaceFiles?.refresh(null);
    window.ProjectsUI?.reset();
    setFilesView(false);
    if (keysDialog.open) keysDialog.close();
    if (document.querySelector("#connectors-dialog")?.open) document.querySelector("#connectors-dialog").close();
    authMessage.textContent = message;
    authMessage.dataset.kind = message ? "notice" : "";
    authMessage.hidden = !message;
    authPassword.value = "";
    authPassword.type = "password";
    updatePasswordToggle();
    if (!authEmail.value) {
      authEmail.value = localStorage.getItem(lastAccountEmailStorageKey) || "";
    }
    authEmail.focus();
  }

  function setAccountDisplay(email) {
    accountEmail.textContent = email || "Account";
    accountAvatar.textContent = (email || "?").trim().charAt(0).toUpperCase() || "?";
    accountPopoverEmail.textContent = email || "";
    accountPopoverEmail.hidden = !email;
  }

  function showAuthenticatedWorkspace(email = "") {
    if (sessionRestoreRetryTimer) {
      window.clearInterval(sessionRestoreRetryTimer);
      sessionRestoreRetryTimer = null;
    }
    if (sessionRestoreScreen) sessionRestoreScreen.hidden = true;
    authScreen.hidden = true;
    appShell.hidden = false;
    setAccountDisplay(email);
    authMessage.textContent = "";
    authMessage.hidden = true;
  }

  function updatePasswordToggle() {
    if (!authPasswordToggle) return;
    const isVisible = authPassword.type === "text";
    authPasswordToggle.setAttribute("aria-label", isVisible ? "Hide password" : "Show password");
    authPasswordToggle.setAttribute("title", isVisible ? "Hide password" : "Show password");
    authPasswordToggle.setAttribute("aria-pressed", String(isVisible));
    authPasswordToggle.querySelector(".password-eye-visible").hidden = isVisible;
    authPasswordToggle.querySelector(".password-eye-hidden").hidden = !isVisible;
  }

  function setAuthMode(mode) {
    authMode = mode;
    const isLogin = mode === "login";
    authTitle.textContent = isLogin ? "Welcome back" : "Create your account";
    authDescription.textContent = isLogin
      ? "Sign in to pick up where you left off. Your saved research will be waiting."
      : "Create an account to keep your research, conversations, and files together.";
    authSubmit.textContent = isLogin ? "Sign in" : "Create account";
    authSwitchCopy.textContent = isLogin ? "New to AgentDesk?" : "Already have an account?";
    authToggle.textContent = isLogin ? "Create an account" : "Sign in";
    authPassword.autocomplete = isLogin ? "current-password" : "new-password";
    authPassword.minLength = isLogin ? 1 : 8;
    if (authPasswordHint) authPasswordHint.hidden = isLogin;
    authPassword.value = "";
    authPassword.type = "password";
    updatePasswordToggle();
    authMessage.textContent = "";
    authMessage.hidden = true;
  }

  function parseErrorPayload(payload, statusCode) {
    const detail = payload?.detail;
    if (typeof detail === "string") return detail;
    if (detail?.message) return detail.message;
    if (detail?.missing_configuration) return `The service needs configuration: ${detail.missing_configuration.join(", ")}. Please contact the administrator.`;
    if (statusCode === 400) return "Please check the information you entered and try again.";
    if (statusCode === 401) return "Those sign-in details weren't recognised. Check your email and password.";
    if (statusCode === 409) return "An account with this email already exists. Try signing in instead.";
    if (statusCode === 422) return "Please enter a valid email address and password. New passwords must be at least 8 characters.";
    if (statusCode === 429) return "Too many attempts in a short time. Please wait a moment and try again.";
    if (statusCode >= 500) return "The service is temporarily unavailable. Please try again shortly.";
    return `Something went wrong (error ${statusCode}). Please try again.`;
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (character) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    })[character]);
  }

  const CITATION_PATTERN = /\[Sources?\s*(\d+(?:\s*[–-]\s*\d+)?(?:\s*,\s*(?:Sources?\s*)?\d+(?:\s*[–-]\s*\d+)?)*)\]/gi;

  function citationChips(inner) {
    const chips = inner.split(/\s*,\s*/).map((part) => {
      const label = part.replace(/Sources?\s*/i, "").trim();
      if (/[–-]/.test(label)) return `<span class="cite cite-range">${label}</span>`;
      return `<a class="cite" data-cite="${label}">${label}</a>`;
    });
    return `<span class="cite-group">${chips.join("")}</span>`;
  }

  function renderInlineMarkdown(value) {
    return escapeHtml(value)
      .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/gi, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
      .replace(CITATION_PATTERN, (match, inner) => citationChips(inner))
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, "$1<em>$2</em>");
  }

  function renderMarkdown(markdown) {
    const output = [];
    const paragraph = [];
    let listType = null;
    let inCode = false;
    let codeLines = [];

    const flushParagraph = () => {
      if (paragraph.length) {
        output.push(`<p>${paragraph.map(renderInlineMarkdown).join(" ")}</p>`);
        paragraph.length = 0;
      }
    };
    const closeList = () => {
      if (listType) {
        output.push(`</${listType}>`);
        listType = null;
      }
    };
    const tableRows = [];
    const splitRow = (row) => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
    const flushTable = () => {
      if (!tableRows.length) return;
      const rows = tableRows.splice(0);
      const isDivider = (row) => /^\s*\|?[\s:|-]+\|?\s*$/.test(row) && row.includes("-");
      const header = splitRow(rows[0]);
      const bodyRows = rows.slice(isDivider(rows[1] || "") ? 2 : 1).filter((row) => !isDivider(row));
      const head = `<thead><tr>${header.map((cell) => `<th>${renderInlineMarkdown(cell)}</th>`).join("")}</tr></thead>`;
      const body = `<tbody>${bodyRows.map((row) => `<tr>${splitRow(row).map((cell) => `<td>${renderInlineMarkdown(cell)}</td>`).join("")}</tr>`).join("")}</tbody>`;
      output.push(`<div class="md-table-wrap"><table>${head}${body}</table></div>`);
    };
    const closeTextBlocks = () => {
      flushTable();
      flushParagraph();
      closeList();
    };

    for (const line of String(markdown || "").split(/\r?\n/)) {
      if (line.trim().startsWith("```")) {
        closeTextBlocks();
        if (inCode) {
          output.push(`<pre><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
          codeLines = [];
          inCode = false;
        } else {
          inCode = true;
        }
        continue;
      }
      if (inCode) {
        codeLines.push(line);
        continue;
      }
      if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
        closeTextBlocks();
        output.push("<hr>");
        continue;
      }
      if (/^\s*\|.*\|\s*$/.test(line)) {
        flushParagraph();
        closeList();
        tableRows.push(line);
        continue;
      }
      flushTable();
      const heading = line.match(/^(#{1,6})\s+(.+)$/);
      if (heading) {
        closeTextBlocks();
        const level = heading[1].length;
        output.push(`<h${level}>${renderInlineMarkdown(heading[2])}</h${level}>`);
        continue;
      }
      const bullet = line.match(/^\s*[-*+]\s+(.+)$/);
      const numbered = line.match(/^\s*\d+[.)]\s+(.+)$/);
      if (bullet || numbered) {
        flushParagraph();
        const targetList = bullet ? "ul" : "ol";
        if (listType !== targetList) {
          closeList();
          listType = targetList;
          output.push(`<${listType}>`);
        }
        output.push(`<li>${renderInlineMarkdown((bullet || numbered)[1])}</li>`);
        continue;
      }
      if (!line.trim()) {
        closeTextBlocks();
        continue;
      }
      closeList();
      paragraph.push(line.trim());
    }
    if (inCode) output.push(`<pre><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
    closeTextBlocks();
    return output.join("\n");
  }

  function isSafeHttpUrl(value) {
    try {
      const parsed = new URL(value);
      return (parsed.protocol === "https:" || parsed.protocol === "http:") && Boolean(parsed.hostname);
    } catch {
      return false;
    }
  }

  function normalizeUrl(value) {
    try {
      const parsed = new URL(value);
      return `${parsed.protocol}//${parsed.hostname.toLowerCase()}${parsed.pathname.replace(/\/+$/, "")}${parsed.search}`;
    } catch {
      return String(value || "");
    }
  }

  function hostnameOf(value) {
    try {
      return new URL(value).hostname.replace(/^www\./, "");
    } catch {
      return "";
    }
  }

  function parseSourcesBlock(block) {
    const entries = new Map();
    String(block).split(/(?=\[Source\s*\d+\])/i).forEach((segment) => {
      const header = segment.match(/^\[Source\s*(\d+)\]/i);
      const urlMatch = segment.match(/https?:\/\/[^\s)\]>]+/);
      if (!header || !urlMatch) return;
      let title = segment.slice(header[0].length).split(/\r?\n/)[0] || "";
      title = title.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1").replace(/[*_`]/g, "").replace(/^[\s:–—-]+/, "").trim();
      if (/^https?:\/\//.test(title)) title = "";
      entries.set(Number(header[1]), { url: urlMatch[0].replace(/[.,;]+$/, ""), title });
    });
    return entries;
  }

  // One place for sources: removes the report's own "Sources" list from the text, turns [Source N]
  // into numbered links, and returns the single, ordered source list for the Sources panel.
  function prepareAnswer(markdown, sources, { streaming = false } = {}) {
    let text = String(markdown || "");
    const safeSources = (Array.isArray(sources) ? sources : []).filter((source) => source && isSafeHttpUrl(source.url));
    let parsed = new Map();

    const headingPattern = /^[ \t]*(?:#{1,6}[ \t]*)?\**(?:Sources|References|Citations)\**[ \t]*:?[ \t]*$/gim;
    let headingMatch = null;
    let match;
    while ((match = headingPattern.exec(text)) !== null) headingMatch = match;
    if (headingMatch) {
      const rest = text.slice(headingMatch.index + headingMatch[0].length);
      const nextHeading = rest.search(/^[ \t]*#{1,6}[ \t]+\S/m);
      const block = nextHeading === -1 ? rest : rest.slice(0, nextHeading);
      const tail = nextHeading === -1 ? "" : rest.slice(nextHeading).trimStart();
      const entries = parseSourcesBlock(block);
      if (streaming || entries.size || safeSources.length) {
        parsed = entries;
        const head = text.slice(0, headingMatch.index).replace(/\s*(?:\n[ \t]*-{3,}[ \t]*)+\s*$/, "").trimEnd();
        text = tail ? `${head}\n\n${tail}` : head;
      }
    }

    const list = [];
    const indexByUrl = new Map();
    const known = new Map(safeSources.map((source) => [normalizeUrl(source.url), source]));
    const add = (item) => {
      const key = normalizeUrl(item.url);
      if (indexByUrl.has(key)) return;
      indexByUrl.set(key, list.length);
      list.push({
        title: item.title || hostnameOf(item.url),
        url: item.url,
        snippet: item.snippet || "",
        quality_score: Number.isFinite(Number(item.quality_score)) ? Number(item.quality_score) : null,
        quality_tier: Number.isFinite(Number(item.quality_tier)) ? Number(item.quality_tier) : null,
        quality_label: typeof item.quality_label === "string" ? item.quality_label : "",
        quality_reason: typeof item.quality_reason === "string" ? item.quality_reason : "",
      });
    };
    [...parsed.entries()].sort((a, b) => a[0] - b[0]).forEach(([, entry]) => {
      if (!isSafeHttpUrl(entry.url)) return;
      const match = known.get(normalizeUrl(entry.url));
      add({
        url: entry.url,
        title: (match && match.title) || entry.title,
        snippet: match ? match.snippet : "",
        quality_score: match ? match.quality_score : null,
        quality_tier: match ? match.quality_tier : null,
        quality_label: match ? match.quality_label : "",
        quality_reason: match ? match.quality_reason : "",
      });
    });
    safeSources.forEach(add);

    const html = renderMarkdown(text).replace(/<a class="cite" data-cite="(\d+)">\d+<\/a>/g, (all, digits) => {
      const number = Number(digits);
      let index = -1;
      const entry = parsed.get(number);
      if (entry) index = indexByUrl.has(normalizeUrl(entry.url)) ? indexByUrl.get(normalizeUrl(entry.url)) : -1;
      else if (!parsed.size && number >= 1 && number <= list.length) index = number - 1;
      if (index < 0) return `<span class="cite cite-unlinked">${number}</span>`;
      const source = list[index];
      const domain = hostnameOf(source.url);
      const label = escapeHtml(domain ? `${source.title} — ${domain}` : source.title);
      return `<a class="cite" href="${escapeHtml(source.url)}" target="_blank" rel="noopener noreferrer" title="${label}" aria-label="Source ${index + 1}: ${label}">${index + 1}</a>`;
    });
    return { html, sources: list };
  }

  function makeSourceGrid(sources) {
    const details = document.createElement("details");
    details.className = "message-source-details";
    const safeSources = (Array.isArray(sources) ? sources : []).filter(
      (source) => source && isSafeHttpUrl(source.url)
    );
    details.dataset.hasSources = String(safeSources.length > 0);
    details.hidden = safeSources.length === 0;
    if (!safeSources.length) return details;

    const summary = document.createElement("summary");
    summary.innerHTML = `<span>Sources</span><span class="source-count">${safeSources.length}</span>`;
    details.append(summary);

    const list = document.createElement("ol");
    list.className = "source-list";
    safeSources.forEach((source, index) => {
      const item = document.createElement("li");
      const row = document.createElement("a");
      row.className = "source-row";
      row.href = source.url;
      row.target = "_blank";
      row.rel = "noopener noreferrer";
      const number = document.createElement("span");
      number.className = "source-index";
      number.textContent = String(index + 1);
      const main = document.createElement("span");
      main.className = "source-main";
      const title = document.createElement("span");
      title.className = "source-title";
      title.textContent = source.title || hostnameOf(source.url) || "Untitled source";
      const domain = document.createElement("span");
      domain.className = "source-domain";
      domain.textContent = hostnameOf(source.url);
      main.append(title, domain);
      const score = Number(source.quality_score);
      const tier = Number(source.quality_tier);
      if (Number.isFinite(score) && Number.isInteger(tier) && tier >= 1 && tier <= 4) {
        const quality = document.createElement("span");
        quality.className = `source-quality source-quality-tier-${tier}`;
        const label = source.quality_label || ({
          1: "Primary / official", 2: "Authoritative research",
          3: "General / unverified", 4: "Community / social",
        }[tier]);
        quality.textContent = `${label} · ${score}/100`;
        quality.title = `${source.quality_reason || "Publisher-domain estimate."} This score prioritises publishers; it does not verify individual claims.`;
        quality.setAttribute("aria-label", `Source quality estimate: ${label}, ${score} out of 100`);
        main.append(quality);
      }
      const open = document.createElement("span");
      open.className = "source-open";
      open.setAttribute("aria-hidden", "true");
      open.textContent = "↗";
      row.append(number, main, open);
      item.append(row);
      list.append(item);
    });
    details.append(list);
    return details;
  }

  function isNearBottom(element, threshold = 72) {
    return element.scrollHeight - element.scrollTop - element.clientHeight < threshold;
  }

  function hideEmptyState() {
    emptyState.hidden = true;
    examples.hidden = true;
  }

  function showEmptyState() {
    const hasMessages = messagesElement.querySelectorAll(".chat-message").length > 0;
    emptyState.hidden = hasMessages;
    examples.hidden = hasMessages;
  }

  const EXPORT_FORMATS = [["pdf", "PDF"], ["docx", "Word"], ["pptx", "PPT"], ["csv", "CSV"], ["md", "MD"]];
  const FORMAT_NAMES = { pdf: "PDF", docx: "Word document", pptx: "PowerPoint", csv: "CSV", md: "Markdown" };

  function setExportData(article, { markdown, sources, title, conversationId }) {
    // Files are created only when the user explicitly requests a format.
    // Normal replies never show generic export controls.
    article._export = {
      markdown: markdown || "", sources: sources || [], title: title || "",
      conversationId: conversationId || currentConversationId || null,
    };
  }

  function saveBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 4000);
  }

  function fallbackFilename(title, format) {
    const slug = String(title || "research-report").toLowerCase()
      .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "research-report";
    return `${slug}.${format}`;
  }

  function responseFilename(response, title, format) {
    const disposition = response.headers.get("Content-Disposition") || "";
    const match = disposition.match(/filename\s*=\s*"?([^";]+)"?/i);
    return match?.[1]?.trim() || fallbackFilename(title, format);
  }

  function getArtifactContainer(article) {
    if (article._artifactContainer) return article._artifactContainer;
    const container = document.createElement("section");
    container.className = "message-artifacts";
    container.hidden = true;
    container.setAttribute("aria-label", "Generated artifacts");
    article._artifactContainer = container;
    const sources = article.querySelector(".message-source-details");
    if (sources) sources.after(container);
    else article.querySelector(".message-body")?.after(container);
    return container;
  }

  function renderArtifactCard(article, artifact) {
    const container = getArtifactContainer(article);
    container.hidden = false;
    if (!artifact.card) {
      const card = document.createElement("div");
      card.className = "artifact-card";
      card.dataset.format = artifact.format;
      const badge = document.createElement("span");
      badge.className = "artifact-file-icon";
      badge.dataset.format = artifact.format;
      badge.textContent = ({ pdf: "PDF", docx: "DOCX", pptx: "PPT", csv: "CSV", md: "MD" })[artifact.format] || artifact.format.toUpperCase();
      const details = document.createElement("div");
      details.className = "artifact-file-details";
      const name = document.createElement("strong");
      name.className = "artifact-file-name";
      const state = document.createElement("span");
      state.className = "artifact-file-state";
      details.append(name, state);
      const actions = document.createElement("div");
      actions.className = "artifact-file-actions";
      const open = document.createElement("button");
      open.type = "button";
      open.className = "artifact-open-button";
      open.textContent = "Open";
      open.addEventListener("click", () => openArtifactPreview(artifact).catch((error) => showError(error.message)));
      const download = document.createElement("button");
      download.type = "button";
      download.className = "artifact-download-button";
      download.textContent = "Download";
      download.addEventListener("click", () => downloadArtifact(artifact).catch((error) => showError(error.message)));
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "artifact-retry-button";
      retry.textContent = "Retry";
      retry.hidden = true;
      retry.addEventListener("click", () => {
        retry.disabled = true;
        generateArtifact(article, artifact.format, artifact.conversationId)
          .catch(() => {})
          .finally(() => { retry.disabled = false; });
      });
      actions.append(open, download, retry);
      card.append(badge, details, actions);
      container.append(card);
      artifact.card = card;
      artifact.nameElement = name;
      artifact.stateElement = state;
      artifact.openButton = open;
      artifact.downloadButton = download;
      artifact.retryButton = retry;
    }
    artifact.nameElement.textContent = artifact.filename || fallbackFilename(artifact.title, artifact.format);
    artifact.stateElement.textContent = artifact.status === "building"
      ? `Generating ${FORMAT_NAMES[artifact.format] || artifact.format.toUpperCase()}…`
      : artifact.status === "failed"
        ? (artifact.error || "Could not generate this file.")
        : "Ready · Open to preview or download";
    artifact.openButton.disabled = artifact.status === "building";
    artifact.downloadButton.disabled = artifact.status === "building";
    artifact.retryButton.hidden = artifact.status !== "failed";
    artifact.openButton.textContent = artifact.status === "building" ? "Working…" : "Open";
    artifact.card.dataset.state = artifact.status || "ready";
  }

  function attachStoredArtifacts(article, files) {
    if (!Array.isArray(files) || !files.length) return;
    article._artifacts = article._artifacts || new Map();
    files.forEach((file) => {
      const artifact = {
        ...file,
        format: file.format,
        title: file.title || file.filename,
        fileId: file.id,
        conversationId: currentConversationId,
        status: "ready",
        article,
      };
      article._artifacts.set(file.format, artifact);
      renderArtifactCard(article, artifact);
    });
  }

  async function generateArtifact(article, format, conversationId) {
    const data = article._export || {};
    if (!(data.markdown || "").trim()) throw new Error("There is no completed answer to export.");
    article._artifacts = article._artifacts || new Map();
    let artifact = article._artifacts.get(format);
    if (artifact?.status === "ready" && artifact.blob) return artifact;
    if (artifact?.promise) return artifact.promise;
    artifact = artifact || {
      format, title: data.title || conversationTitle.textContent || "Research report",
      markdown: data.markdown, sources: data.sources || [],
    };
    Object.assign(artifact, {
      format,
      title: data.title || artifact.title || conversationTitle.textContent || "Research report",
      markdown: data.markdown,
      sources: data.sources || [],
      conversationId: conversationId || data.conversationId || currentConversationId || null,
      article,
      status: "building",
      error: "",
    });
    artifact.filename = artifact.filename || fallbackFilename(artifact.title, format);
    article._artifacts.set(format, artifact);
    renderArtifactCard(article, artifact);

    artifact.promise = (async () => {
      try {
        const response = await apiFetch("/api/v1/export", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "*/*" },
          body: JSON.stringify({
            format,
            title: String(artifact.title).slice(0, 80),
            conversation_id: artifact.conversationId,
            markdown: artifact.markdown,
            sources: (artifact.sources || []).filter((source) => source?.url)
              .map((source) => ({
                title: String(source.title || source.url).slice(0, 500),
                url: source.url,
                snippet: String(source.snippet || "").slice(0, 1200),
              })),
          }),
        });
        if (!response.ok) {
          const payload = await response.json().catch(() => ({}));
          throw new Error(parseErrorPayload(payload, response.status));
        }
        const blob = await response.blob();
        if (!blob.size) throw new Error(`The ${FORMAT_NAMES[format] || format.toUpperCase()} export was empty.`);
        artifact.blob = blob;
        artifact.filename = responseFilename(response, artifact.title, format);
        artifact.status = "ready";
        artifact.fileId = null;
        renderArtifactCard(article, artifact);
        refreshFilesForConversation(artifact.conversationId);
        return artifact;
      } catch (error) {
        artifact.status = "failed";
        artifact.error = error instanceof Error ? error.message : "Could not generate this file.";
        renderArtifactCard(article, artifact);
        throw error;
      } finally {
        artifact.promise = null;
      }
    })();
    return artifact.promise;
  }

  function requestedFormatsFor(data) {
    return Array.isArray(data) ? [...new Set(data)].filter((format) => EXPORT_FORMATS.some(([key]) => key === format)) : [];
  }

  async function autoGenerateArtifacts(article, requested, conversationId) {
    const formats = requestedFormatsFor(requested);
    if (!formats.length) return;

    const data = article._export || {};
    const targetConversationId = conversationId || data.conversationId || currentConversationId || null;
    const targetTitle = String(data.title || conversationTitle.textContent || "Research report").replace(/\s+/g, " ").trim().toLowerCase();
    article._artifacts = article._artifacts || new Map();

    // The backend records explicitly requested files with the completed answer. Reuse those
    // records instead of exporting and recording the same artifact a second time.
    let storedFiles = [];
    if (targetConversationId) {
      try {
        const response = await apiFetch(`/api/v1/conversations/${encodeURIComponent(targetConversationId)}/files`);
        if (response.ok) storedFiles = await response.json().catch(() => []);
      } catch { /* Fall back to direct generation if listing is unavailable. */ }
    }

    await Promise.all(formats.map(async (format) => {
      const stored = (Array.isArray(storedFiles) ? storedFiles : []).find((file) =>
        file.format === format && String(file.title || "").replace(/\s+/g, " ").trim().toLowerCase() === targetTitle
      );
      if (stored) {
        const artifact = {
          ...stored,
          format,
          title: stored.title || data.title || "Research report",
          filename: stored.filename || fallbackFilename(data.title, format),
          fileId: stored.id,
          conversationId: targetConversationId,
          article,
          status: "ready",
        };
        article._artifacts.set(format, artifact);
        renderArtifactCard(article, artifact);
        return;
      }

      const artifact = {
        format,
        title: data.title || conversationTitle.textContent || "Research report",
        filename: fallbackFilename(data.title || conversationTitle.textContent, format),
        markdown: data.markdown,
        sources: data.sources || [],
        conversationId: targetConversationId,
        article,
        status: "building",
      };
      article._artifacts.set(format, artifact);
      renderArtifactCard(article, artifact);
      try {
        await generateArtifact(article, format, targetConversationId);
      } catch { /* A failed artifact remains visible with its error and Retry control. */ }
    }));

    await refreshFilesForConversation(targetConversationId);
  }

  function parseCsvPreview(text) {
    const rows = [];
    let row = [], cell = "", quoted = false;
    const input = String(text || "").replace(/^\uFEFF/, "");
    for (let i = 0; i < input.length; i += 1) {
      const ch = input[i];
      if (ch === '"' && quoted && input[i + 1] === '"') { cell += '"'; i += 1; }
      else if (ch === '"') quoted = !quoted;
      else if (ch === "," && !quoted) { row.push(cell); cell = ""; }
      else if ((ch === "\n" || ch === "\r") && !quoted) {
        if (ch === "\r" && input[i + 1] === "\n") i += 1;
        row.push(cell); cell = "";
        if (row.some((value) => value.length)) rows.push(row);
        row = [];
      } else cell += ch;
    }
    row.push(cell);
    if (row.some((value) => value.length)) rows.push(row);
    return rows;
  }

  function renderCsvPreview(rows) {
    const table = document.createElement("table");
    table.className = "artifact-csv-table";
    rows.forEach((row, rowIndex) => {
      const tr = document.createElement("tr");
      row.forEach((value) => {
        const cell = document.createElement(rowIndex === 0 ? "th" : "td");
        cell.textContent = value;
        tr.append(cell);
      });
      table.append(tr);
    });
    artifactPreview.append(table);
  }

  async function openArtifactPreview(artifact) {
    activeArtifact = artifact;
    if (activePreviewUrl) URL.revokeObjectURL(activePreviewUrl);
    activePreviewUrl = null;
    artifactPreview.replaceChildren();
    artifactDialogTitle.textContent = artifact.title || artifact.filename || "Artifact";
    artifactDialogMeta.textContent = `${FORMAT_NAMES[artifact.format] || artifact.format.toUpperCase()} · ${artifact.filename || "Generated file"}`;
    if (artifact.fileId && !artifact.markdown) {
      const response = await apiFetch(`/api/v1/files/${encodeURIComponent(artifact.fileId)}/preview`);
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(parseErrorPayload(payload, response.status));
      Object.assign(artifact, payload);
    }
    if (["pdf", "csv"].includes(artifact.format) && !artifact.blob && artifact.fileId) {
      const response = await apiFetch(`/api/v1/files/${encodeURIComponent(artifact.fileId)}/download`);
      if (response.ok) artifact.blob = await response.blob();
    }
    if (artifact.format === "pdf" && artifact.blob) {
      activePreviewUrl = URL.createObjectURL(artifact.blob);
      const frame = document.createElement("iframe");
      frame.className = "artifact-pdf-frame";
      frame.title = artifact.filename || "PDF preview";
      frame.src = activePreviewUrl;
      artifactPreview.append(frame);
    } else if (artifact.format === "csv" && artifact.blob) {
      const rows = parseCsvPreview(await artifact.blob.text());
      renderCsvPreview(rows);
    } else {
      if (artifact.format === "pptx") {
        const note = document.createElement("p");
        note.className = "artifact-preview-note";
        note.textContent = "PowerPoint is ready to download. This preview shows the report content; open the .pptx file in PowerPoint or a compatible presentation app to view the editable slides.";
        artifactPreview.append(note);
      } else if (artifact.format === "docx") {
        const note = document.createElement("p");
        note.className = "artifact-preview-note";
        note.textContent = "Word document preview. The editable .docx is ready to download; open it in Microsoft Word or a compatible word processor for full formatting.";
        artifactPreview.append(note);
      } else if (artifact.format === "csv") {
        const note = document.createElement("p");
        note.className = "artifact-preview-note";
        note.textContent = "CSV preview is shown as the report content until the generated spreadsheet is downloaded.";
        artifactPreview.append(note);
      }
      const markdown = document.createElement("div");
      markdown.className = "artifact-markdown-preview message-body";
      markdown.innerHTML = renderMarkdown(artifact.markdown || "No preview content is available.");
      artifactPreview.append(markdown);
    }
    artifactDialogDownload.textContent = `Download ${({ pdf: "PDF", docx: "Word document", pptx: "PowerPoint", csv: "CSV", md: "Markdown" })[artifact.format] || "file"}`;
    if (!artifactDialog.open) artifactDialog.showModal();
  }

  async function openStoredFile(file) {
    try {
      await openArtifactPreview({
        ...file,
        fileId: file.id,
        title: file.title || file.filename,
        status: "ready",
      });
    } catch (error) {
      showError(error instanceof Error ? error.message : "Could not open this artifact.");
    }
  }

  async function downloadArtifact(artifact) {
    let blob = artifact.blob;
    if (!blob && artifact.fileId) {
      const response = await apiFetch(`/api/v1/files/${encodeURIComponent(artifact.fileId)}/download`);
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(parseErrorPayload(payload, response.status));
      }
      blob = await response.blob();
      artifact.blob = blob;
    }
    if (!blob && artifact.article) {
      const generated = await generateArtifact(artifact.article, artifact.format, artifact.conversationId);
      blob = generated.blob;
      artifact.filename = generated.filename;
    }
    if (!blob) throw new Error("This artifact is not ready to download yet. Retry generation.");
    saveBlob(blob, artifact.filename || fallbackFilename(artifact.title, artifact.format));
  }

  async function downloadExport(article, format, button) {
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "…";
    try {
      const data = article._export || {};
      const artifact = await generateArtifact(article, format, data.conversationId || currentConversationId);
      await downloadArtifact(artifact);
    } catch (error) {
      showError(error instanceof Error ? error.message : "Could not create the file.");
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  }

  function setAnswerIdentity(article, requestId, conversationId) {
    if (requestId) article.dataset.requestId = requestId;
    if (conversationId) article.dataset.conversationId = conversationId;
    if (requestId && article._rate) article._rate.hidden = false;
  }

  function setMessageIdentity(article, messageId) {
    if (!article || messageId == null) return;
    article.dataset.messageId = String(messageId);
    article._messageId = Number(messageId);
    article.querySelectorAll(".message-edit, .message-regenerate, .message-canvas-open").forEach((button) => {
      button.disabled = false;
    });
  }

  function updateEditContext() {
    if (editContext) editContext.hidden = !pendingEdit;
    if (buttonLabel) buttonLabel.textContent = pendingEdit ? "Update & send" : "Send";
  }

  function beginEditMessage(userArticle, { regenerate = false } = {}) {
    if (isStreaming || !userArticle) return;
    const messageId = userArticle.dataset.messageId;
    const prompt = userArticle.querySelector(".message-body")?.textContent?.trim() || "";
    if (!messageId || !prompt) {
      showToast("This message is not saved yet. Try again after the response finishes.", "info");
      return;
    }
    pendingEdit = { messageId: Number(messageId), query: prompt };
    queryInput.value = prompt;
    queryInput.style.height = "auto";
    updateEditContext();
    queryInput.focus();
    queryInput.setSelectionRange(queryInput.value.length, queryInput.value.length);
    if (regenerate) form.requestSubmit();
  }

  async function bindLatestMessageIds(requestId) {
    if (!currentConversationId) return;
    try {
      const response = await apiFetch(`/api/v1/conversations/${encodeURIComponent(currentConversationId)}?limit=500`);
      if (!response.ok) return;
      const payload = await response.json().catch(() => ({}));
      const saved = Array.isArray(payload.messages) ? payload.messages : [];
      const assistantMessage = [...saved].reverse().find((message) =>
        message.role === "assistant" && (!requestId || message.request_id === requestId)
      );
      if (!assistantMessage) return;
      const userMessage = [...saved].reverse().find((message) =>
        message.role === "user" && Number(message.id) < Number(assistantMessage.id)
      );
      const assistantArticle = [...messagesElement.querySelectorAll(".assistant-message")].reverse()
        .find((article) => !requestId || article.dataset.requestId === requestId);
      if (assistantArticle) setMessageIdentity(assistantArticle, assistantMessage.id);
      if (userMessage) {
        const userArticle = assistantArticle?.previousElementSibling?.matches(".user-message")
          ? assistantArticle.previousElementSibling
          : [...messagesElement.querySelectorAll(".user-message")].reverse().find((article) =>
            article.querySelector(".message-body")?.textContent?.trim() === userMessage.content
          );
        if (userArticle) setMessageIdentity(userArticle, userMessage.id);
      }
      renderChatUsageSummary(payload.usage_summary || null);
    } catch { /* Message actions remain disabled until a saved ID can be read. */ }
  }

  async function submitRating(article, vote) {
    const requestId = article.dataset.requestId;
    const conversationId = article.dataset.conversationId || currentConversationId;
    if (!requestId || !conversationId) return;
    const buttons = article.querySelectorAll(".message-rate-button");
    const previous = article.dataset.rating || "";
    buttons.forEach((button) => { button.disabled = true; });
    try {
      const response = await apiFetch("/api/v1/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ conversation_id: conversationId, request_id: requestId, vote }),
      });
      if (!response.ok) throw new Error("rating failed");
      article.dataset.rating = vote;
      buttons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.vote === vote)));
      showToast(vote === "up" ? "Thanks for the feedback." : "Thanks, that helps us improve.", "success", 2200);
    } catch {
      article.dataset.rating = previous;
      showToast("Your rating couldn't be saved. Please try again.", "error", 3500);
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
    }
  }

  function appendMessage(role, content, options = {}) {
    hideEmptyState();
    const article = document.createElement("article");
    article.className = `chat-message ${role === "user" ? "user-message" : "assistant-message"}`;
    article.dataset.role = role;
    if (options.message_id != null) setMessageIdentity(article, options.message_id);

    const header = document.createElement("div");
    header.className = "message-header";
    const identity = document.createElement("div");
    identity.className = "message-identity";
    const routeBadge = document.createElement("span");
    routeBadge.className = "message-route";
    routeBadge.hidden = true;

    if (role === "user") {
      const author = document.createElement("span");
      author.className = "message-author";
      author.textContent = "You";
      identity.append(author);
    } else {
      const avatar = document.createElement("span");
      avatar.className = "assistant-avatar";
      avatar.setAttribute("aria-hidden", "true");
      avatar.textContent = "✳";
      const author = document.createElement("span");
      author.className = "message-author";
      author.textContent = assistantDisplayName;
      identity.append(avatar, author, routeBadge);
    }
    header.append(identity);

    const body = document.createElement("div");
    body.className = "message-body";
    let preparedAnswer = null;
    if (role === "user") {
      body.textContent = content || "";
      if (options.attachments?.length && window.AttachmentsUI) body.append(window.AttachmentsUI.chips(options.attachments));
    } else {
      if (options.streaming) {
        body.innerHTML = '<span class="typing-dots" role="status" aria-label="Thinking"><i></i><i></i><i></i></span>';
      } else {
        preparedAnswer = prepareAnswer(content || "", options.sources || []);
        body.innerHTML = preparedAnswer.html;
      }
      const actions = document.createElement("div");
      actions.className = "message-header-actions";
      const collapseButton = document.createElement("button");
      collapseButton.type = "button";
      collapseButton.className = "message-collapse";
      collapseButton.textContent = "Collapse";
      collapseButton.setAttribute("aria-expanded", "true");
      collapseButton.hidden = Boolean(options.streaming);
      collapseButton.addEventListener("click", () => {
        const isExpanded = collapseButton.getAttribute("aria-expanded") === "true";
        body.hidden = isExpanded;
        collapseButton.setAttribute("aria-expanded", String(!isExpanded));
        collapseButton.textContent = isExpanded ? "Expand" : "Collapse";
      });
      actions.append(collapseButton);
      header.append(actions);
      if (options.route) {
        routeBadge.textContent = options.route === "research" ? "Web research" : chatBadgeText(options.sources, options.tool_calls);
        routeBadge.dataset.route = options.route;
        routeBadge.hidden = false;
      }
      article.dataset.route = options.route || "";
    }
    const progress = document.createElement("section");
    progress.className = "activity-panel";
    progress.hidden = true;
    progress.setAttribute("aria-label", "Agent activity");
    progress.innerHTML = `
      <div class="activity-heading">
        <div class="activity-orb" data-state="active" aria-hidden="true"><span></span></div>
        <div class="activity-heading-copy">
          <div class="activity-eyebrow">LIVE WORKFLOW</div>
          <div class="activity-current" role="status" aria-live="polite">Connecting to the agent…</div>
        </div>
        <span class="activity-live-badge" data-state="active"><span class="activity-live-dot"></span><span class="activity-live-label">LIVE</span></span>
      </div>
      <div class="activity-progress" data-state="active" role="progressbar" aria-label="Agent is working" aria-valuemin="0" aria-valuemax="100" aria-valuetext="In progress">
        <span></span>
      </div>
      <div class="activity-summary"><span class="activity-count">Waiting for live agent events…</span><span class="activity-elapsed" role="timer" aria-live="off">Elapsed 0s</span><span class="activity-source-count"></span></div>
      <div class="agent-roster" aria-label="Sub-agents status" hidden>
        <span class="roster-chip" data-roster="planner" data-state="idle"><i></i>Lead Agent</span>
        <span class="roster-chip" data-roster="search" data-state="idle"><i></i>Researchers</span>
        <span class="roster-chip" data-roster="gaps" data-state="idle"><i></i>Evidence</span>
        <span class="roster-chip" data-roster="writer" data-state="idle"><i></i>Writer</span>
        <span class="roster-chip" data-roster="verifier" data-state="idle"><i></i>Verifier</span>
        <span class="roster-chip" data-roster="reviewer" data-state="idle"><i></i>Reviewer</span>
        <span class="roster-chip" data-roster="revision" data-state="idle" hidden><i></i>Revision</span>
      </div>
      <details class="activity-details">
        <summary><span>Show agent workflow</span><span class="activity-details-hint">Live steps and tool calls</span></summary>
        <div class="agent-tree-scroll">
          <section class="agent-node agent-node-main" data-agent-node="main">
            <div class="agent-node-header">
              <span class="agent-node-icon" aria-hidden="true">⌘</span>
              <div class="agent-node-copy"><span class="agent-node-name">Main Agent</span><span class="agent-node-subtitle">Understands the request and coordinates the response</span></div>
              <span class="agent-node-state" data-agent-state="main" data-state="started">WORKING</span>
            </div>
            <div class="agent-node-body">
              <ol class="activity-timeline activity-main-timeline" data-agent-timeline="main"></ol>
              <section class="agent-node agent-node-research" data-agent-node="research" hidden>
                <div class="agent-node-header">
                  <span class="agent-node-icon" aria-hidden="true">⌕</span>
                  <div class="agent-node-copy"><span class="agent-node-name">${escapeHtml(assistantDisplayName)}</span><span class="agent-node-subtitle">Deep Agent Pipeline: lead agent plans, parallel researchers gather evidence; the report is then written, verified and reviewed</span></div>
                  <span class="agent-node-state" data-agent-state="research" data-state="info">WAITING</span>
                </div>
                <p class="agent-node-summary" data-agent-summary="research">Waiting for the main agent to delegate a research task.</p>
                <div class="agent-node-body">
                  <details class="agent-subagent" data-subagent="planner">
                    <summary><span class="agent-subagent-name">Lead Agent · Plan &amp; Validation</span><span class="agent-subagent-count"></span></summary>
                    <ol class="agent-subagent-events" data-subagent-events="planner"></ol>
                  </details>
                  <details class="agent-subagent" data-subagent="search">
                    <summary><span class="agent-subagent-name">Parallel Researchers</span><span class="agent-subagent-count"></span></summary>
                    <ol class="agent-subagent-events" data-subagent-events="search"></ol>
                  </details>
                  <details class="agent-subagent" data-subagent="gaps">
                    <summary><span class="agent-subagent-name">Evidence · Coverage Check</span><span class="agent-subagent-count"></span></summary>
                    <ol class="agent-subagent-events" data-subagent-events="gaps"></ol>
                  </details>
                  <details class="agent-subagent" data-subagent="writer">
                    <summary><span class="agent-subagent-name">Hybrid Writer · Final report</span><span class="agent-subagent-count"></span></summary>
                    <ol class="agent-subagent-events" data-subagent-events="writer"></ol>
                  </details>
                  ${`
                    <details class="agent-subagent" data-subagent="verifier">
                      <summary><span class="agent-subagent-name">Claim Verifier</span><span class="agent-subagent-count"></span></summary>
                      <ol class="agent-subagent-events" data-subagent-events="verifier"></ol>
                    </details>
                    <details class="agent-subagent" data-subagent="reviewer">
                      <summary><span class="agent-subagent-name">Research Reviewer</span><span class="agent-subagent-count"></span></summary>
                      <ol class="agent-subagent-events" data-subagent-events="reviewer"></ol>
                    </details>
                    <details class="agent-subagent" data-subagent="revision">
                      <summary><span class="agent-subagent-name">Revision Cycle</span><span class="agent-subagent-count"></span></summary>
                      <ol class="agent-subagent-events" data-subagent-events="revision"></ol>
                    </details>
                  `}
                </div>
              </section>
            </div>
          </section>
        </div>
      </details>`;
    const activityDetails = progress.querySelector(".activity-details");
    activityDetails.addEventListener("toggle", () => {
      const label = activityDetails.querySelector("summary span:first-child");
      if (label) label.textContent = activityDetails.open ? "Hide agent workflow" : "Show agent workflow";
    });
    const toolCalls = document.createElement("div");
    toolCalls.className = "tool-calls";
    toolCalls.hidden = true;
    article.append(header, progress, toolCalls, body);
    const activityItems = new Map();

    const sources = makeSourceGrid(preparedAnswer ? preparedAnswer.sources : (options.sources || []));
    article.append(sources);
    const artifactContainer = document.createElement("section");
    artifactContainer.className = "message-artifacts";
    artifactContainer.hidden = true;
    artifactContainer.setAttribute("aria-label", "Generated artifacts");
    article.append(artifactContainer);
    article._artifactContainer = artifactContainer;

    const footer = document.createElement("div");
    footer.className = "message-footer";
    const meta = document.createElement("span");
    meta.className = "message-meta";
    const timestamp = options.created_at ? new Date(options.created_at) : null;
    meta.textContent = timestamp && !Number.isNaN(timestamp.getTime())
      ? timestamp.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })
      : "";
    footer.append(meta);

    if (role === "user") {
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "message-edit";
      edit.textContent = "Edit";
      edit.title = "Edit this question and replace later turns";
      edit.disabled = options.message_id == null;
      edit.addEventListener("click", () => beginEditMessage(article));
      footer.append(edit);
    }

    if (role === "assistant") {
      const regenerate = document.createElement("button");
      regenerate.type = "button";
      regenerate.className = "message-regenerate";
      regenerate.textContent = "Regenerate";
      regenerate.title = "Regenerate this answer from its question";
      regenerate.disabled = options.message_id == null;
      regenerate.addEventListener("click", () => {
        const previousUser = article.previousElementSibling?.matches(".user-message")
          ? article.previousElementSibling
          : null;
        beginEditMessage(previousUser, { regenerate: true });
      });

      const canvas = document.createElement("button");
      canvas.type = "button";
      canvas.className = "message-canvas-open";
      canvas.textContent = "Open in canvas";
      canvas.title = "Open this response in the artifact canvas";
      canvas.disabled = options.message_id == null;
      canvas.addEventListener("click", () => openReportCanvas(article));
      footer.append(regenerate, canvas);

      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "message-copy";
      copy.textContent = "Copy";
      copy.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(body.innerText || "");
          copy.textContent = "Copied";
          window.setTimeout(() => { copy.textContent = "Copy"; }, 1200);
        } catch {
          copy.textContent = "Copy unavailable";
        }
      });
      footer.append(copy);

      // Thumbs up/down: the score is attached to this answer's LangSmith trace (hidden until the answer has a request id).
      const rate = document.createElement("span");
      rate.className = "message-rate";
      rate.hidden = true;
      rate.setAttribute("role", "group");
      rate.setAttribute("aria-label", "Rate this answer");
      [["up", "👍", "Good answer"], ["down", "👎", "Poor answer"]].forEach(([vote, glyph, label]) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "message-rate-button";
        button.dataset.vote = vote;
        button.setAttribute("aria-label", label);
        button.setAttribute("aria-pressed", "false");
        button.title = label;
        button.textContent = glyph;
        button.addEventListener("click", () => submitRating(article, vote));
        rate.append(button);
      });
      footer.append(rate);
      article._rate = rate;
      if (options.request_id) setAnswerIdentity(article, options.request_id, options.conversation_id);

      const isStopNote = /^_(Response|Research) stopped/.test((content || "").trim());
      article._export = {
        markdown: options.export_markdown || content || "",
        sources: options.sources || [],
        title: options.export_title || "",
      };
      if (isStopNote) article._export.markdown = "";
    }
    let usageWrap = null;
    if (role === "assistant") {
      usageWrap = document.createElement("div");
      usageWrap.className = "message-usage";
      const usageToggle = document.createElement("button");
      usageToggle.type = "button";
      usageToggle.className = "usage-line";
      usageToggle.setAttribute("aria-expanded", "false");
      usageToggle.textContent = "Usage not recorded";
      const usagePanel = document.createElement("div");
      usagePanel.className = "usage-panel";
      usagePanel.hidden = true;
      usagePanel.setAttribute("aria-label", "Prompt usage breakdown");
      usageToggle.addEventListener("click", () => {
        if (usageToggle.disabled) return;
        const isOpening = usagePanel.hidden;
        usagePanel.hidden = !isOpening;
        usageToggle.setAttribute("aria-expanded", String(isOpening));
      });
      usageWrap.append(usageToggle, usagePanel);
    }
    article.append(footer);
    if (usageWrap) article.append(usageWrap);
    messagesElement.append(article);
    if (usageWrap) renderMessageUsage(article, options.usage || null, { pending: Boolean(options.streaming) });
    messagesElement.scrollTop = messagesElement.scrollHeight;
    return {
      article,
      body,
      usageWrap,
      progress,
      toolCalls,
      toolCards: new Map(),
      activityItems,
      activityCurrent: progress.querySelector(".activity-current"),
      activityLiveBadge: progress.querySelector(".activity-live-badge"),
      activityCount: progress.querySelector(".activity-count"),
      activityElapsed: progress.querySelector(".activity-elapsed"),
      activitySourceCount: progress.querySelector(".activity-source-count"),
      activityTimeline: progress.querySelector(".agent-tree-scroll"),
      mainTimeline: progress.querySelector(".activity-main-timeline"),
      researchNode: progress.querySelector('[data-agent-node="research"]'),
      mainState: progress.querySelector('[data-agent-state="main"]'),
      researchState: progress.querySelector('[data-agent-state="research"]'),
      researchSummary: progress.querySelector('[data-agent-summary="research"]'),
      subagentGroups: new Map([...progress.querySelectorAll(".agent-subagent")].map((group) => [group.dataset.subagent, group])),
      activityDetails: progress.querySelector(".activity-details"),
      activityProgress: progress.querySelector(".activity-progress"),
      activityOrb: progress.querySelector(".activity-orb"),
      roster: progress.querySelector(".agent-roster"),
      sources,
      meta,
      routeBadge,
      collapseButton: header.querySelector(".message-collapse"),
      autoOpenedTimeline: false,
    };
  }

  function formatDuration(durationMs) {
    const totalSeconds = Math.max(0, Math.round(durationMs / 1000));
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);
    const seconds = totalSeconds % 60;
    if (hours) return `${hours}h ${minutes}m ${seconds}s`;
    if (minutes) return `${minutes}m ${seconds}s`;
    return `${seconds}s`;
  }

  function formatTokenCount(value) {
    const tokens = Math.max(0, Number(value) || 0);
    if (tokens >= 1_000_000) return `${(tokens / 1_000_000).toFixed(1).replace(/\.0$/, "")}m`;
    if (tokens >= 1_000) return `${(tokens / 1_000).toFixed(1).replace(/\.0$/, "")}k`;
    return Math.round(tokens).toLocaleString();
  }

  function formatExactTokens(value) {
    return Math.max(0, Math.round(Number(value) || 0)).toLocaleString("en-US");
  }

  function formatPreciseDuration(durationMs) {
    const ms = Math.max(0, Number(durationMs) || 0);
    if (ms < 1000) return `${Math.round(ms)}ms`;
    if (ms < 60_000) return `${(ms / 1000).toFixed(1).replace(/\.0$/, "")}s`;
    const minutes = Math.floor(ms / 60_000);
    const seconds = ((ms % 60_000) / 1000).toFixed(1).replace(/\.0$/, "");
    return `${minutes}m ${seconds}s`;
  }

  function callDurationSum(report) {
    if (report && report.llm_elapsed_ms != null) return Math.max(0, Number(report.llm_elapsed_ms) || 0);
    return (Array.isArray(report?.calls) ? report.calls : []).reduce(
      (sum, call) => sum + Math.max(0, Number(call?.duration_ms) || 0), 0,
    );
  }

  function usageMetricComplete(report, metric) {
    const specific = report?.[`${metric}_tokens_complete`];
    if (specific != null) return specific !== false;
    const calls = Array.isArray(report?.calls) ? report.calls : [];
    if (calls.length) {
      const tokenKey = `${metric}_tokens`;
      return calls.every((call) => call?.[tokenKey] != null);
    }
    return report?.tokens_complete !== false;
  }

  function reportedMetricCalls(report, metric) {
    const explicitCount = report?.[`${metric}_tokens_reported_calls`];
    if (explicitCount != null) return Math.max(0, Number(explicitCount) || 0);
    const tokenKey = `${metric}_tokens`;
    return (Array.isArray(report?.calls) ? report.calls : []).filter((call) => call?.[tokenKey] != null).length;
  }

  function totalMetricLabel(report, metric) {
    const value = report?.[`${metric}_tokens`];
    const totalCalls = Number(report?.total_calls ?? (Array.isArray(report?.calls) ? report.calls.length : 0));
    if (usageMetricComplete(report, metric)) return formatExactTokens(value || 0);
    const reportedCalls = reportedMetricCalls(report, metric);
    if (reportedCalls === 0 && totalCalls > 0) return "—";
    return formatExactTokens(value || 0);
  }

  function usageTokenLabel(report) {
    return `${formatTokenCount(report.total_tokens || 0)} tokens`;
  }

  // Estimated list-price cost in USD. "≥" marks a partial total (some call could not be priced).
  function formatCost(usd) {
    const value = Number(usd || 0);
    if (value === 0) return "$0";
    if (value < 0.01) return `$${value.toFixed(4)}`;
    return `$${value.toFixed(value < 1 ? 3 : 2)}`;
  }

  function costLabel(report) {
    if (report?.cost_usd == null) return "";
    return `${report.cost_complete === false ? "≥" : "~"}${formatCost(report.cost_usd)}`;
  }

  function costTooltip(report) {
    const unpriced = Array.isArray(report?.cost_unpriced_models) ? report.cost_unpriced_models : [];
    return "Estimated at provider list prices; free-tier keys are not actually charged."
      + (unpriced.length ? ` No price is configured for: ${unpriced.join(", ")} (set MODEL_PRICING_JSON).` : "");
  }

  function usageLineLabel(report) {
    const pieces = [
      `${Number(report.total_calls || 0)} calls`,
      usageTokenLabel(report),
    ];
    if (costLabel(report)) pieces.push(costLabel(report));
    pieces.push(formatDuration(report.total_elapsed_ms || 0));
    if (report.fallback_used) pieces.push("Groq fallback");
    return pieces.join(" · ");
  }

  function renderChatUsageSummary(summary) {
    if (!conversationUsageSummary) return;
    if (!summary || !Number(summary.prompt_count || 0)) {
      conversationUsageSummary.textContent = "Chat total: not recorded";
      conversationUsageSummary.title = "Usage data is not recorded for this chat yet.";
      return;
    }
    const prompts = `${Number(summary.prompt_count || 0)} prompt${Number(summary.prompt_count || 0) === 1 ? "" : "s"}`;
    const calls = `${Number(summary.total_calls || 0)} calls`;
    const promptWallTime = formatDuration(summary.total_elapsed_ms || 0);
    const cumulativeCallTime = formatDuration(callDurationSum(summary));
    conversationUsageSummary.textContent = `Chat total · ${prompts} · ${calls} · ${usageTokenLabel(summary)}${costLabel(summary) ? ` · ${costLabel(summary)}` : ""} · ${promptWallTime} summed prompt time · ${cumulativeCallTime} cumulative LLM time${summary.fallback_used ? " · Groq fallback" : ""}`;
    conversationUsageSummary.title = `Totals across saved prompts. Prompt times are summed, not the conversation's real elapsed age. LLM-call time is the sum of provider-call durations and can overlap. Searches: ${Number(summary.search_count || 0)}; rewrite attempts: ${Number(summary.rewrite_attempts || 0)}; ${summary.fallback_used ? "Gemini-to-Groq fallback used" : "no Groq fallback recorded"}.`;
  }

  function renderMessageUsage(article, report, options = {}) {
    const toggle = article.querySelector(".usage-line");
    const panel = article.querySelector(".usage-panel");
    if (!toggle || !panel) return;
    panel.replaceChildren();
    panel.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    if (!report || report.recorded === false) {
      toggle.disabled = true;
      toggle.textContent = options.pending ? "Recording usage…" : "Usage not recorded";
      toggle.title = options.pending ? "Usage details will be available when the answer completes." : "No usage data was saved for this answer.";
      return;
    }
    toggle.disabled = false;
    toggle.textContent = usageLineLabel(report);
    toggle.title = "End-to-end prompt wall time. Click to show per-call usage details." + (costLabel(report) ? ` Cost: ${costTooltip(report)}` : "");

    const metrics = document.createElement("p");
    metrics.className = "usage-panel-summary";
    metrics.textContent = `Searches: ${Number(report.search_count || 0)} · Rewrite attempts: ${Number(report.rewrite_attempts || 0)} · Gemini → Groq fallback: ${report.fallback_used ? "Yes" : "No"}`;
    panel.append(metrics);

    const timing = document.createElement("p");
    timing.className = "usage-panel-note";
    timing.textContent = `Prompt wall time: ${formatDuration(report.total_elapsed_ms || 0)} · Combined provider-call time: ${formatPreciseDuration(callDurationSum(report))}. Provider-call durations can overlap, so these figures are not expected to add up.`;
    panel.append(timing);

    if (costLabel(report)) {
      const costNote = document.createElement("p");
      costNote.className = "usage-panel-note";
      costNote.textContent = `Estimated cost ${costLabel(report)}. ${costTooltip(report)}`;
      panel.append(costNote);
    }

    const tokenSemantics = document.createElement("p");
    tokenSemantics.className = "usage-panel-note";
    tokenSemantics.textContent = "Total tokens = input + output for every call. Reasoning tokens are already part of the output tokens and are not added again.";
    panel.append(tokenSemantics);

    const scroller = document.createElement("div");
    scroller.className = "usage-table-scroll";
    const table = document.createElement("table");
    table.className = "usage-table";
    const headers = ["Step", "Model", "Input tokens", "Output tokens", "Reasoning", "Est. cost", "Time", "Fallback", "Status"];
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    headers.forEach((label) => {
      const cell = document.createElement("th");
      cell.scope = "col";
      cell.textContent = label;
      headRow.append(cell);
    });
    thead.append(headRow);
    const tbody = document.createElement("tbody");
    const calls = Array.isArray(report.calls) ? report.calls : [];
    const displayStep = (step) => ({
      router: "Router", planner: "Planner", "gap analyst": "Gap analyst", writer: "Writer",
      reviewer: "Reviewer", summary: "Summary", verifier: "Verifier", agent: "Agent",
    }[String(step || "agent").toLowerCase()] || String(step || "Agent"));
    const displayTokens = (value) => value == null ? "—" : formatExactTokens(value);
    const displayReasoning = (call) => (
      call.reasoning_tokens == null ? "—" : formatExactTokens(call.reasoning_tokens)
    );
    calls.forEach((call) => {
      const row = document.createElement("tr");
      const values = [
        displayStep(call.step), call.model || "Unknown model", displayTokens(call.input_tokens),
        displayTokens(call.output_tokens), displayReasoning(call),
        call.cost_usd == null ? "—" : `~${formatCost(call.cost_usd)}`,
        formatPreciseDuration(call.duration_ms || 0), call.fallback ? "Yes" : "No",
        call.status === "error" ? "Failed" : "Success",
      ];
      values.forEach((value, index) => {
        const cell = document.createElement("td");
        cell.textContent = String(value);
        if (index === 1) cell.className = "usage-model-cell";
        if (call.status === "error" && index >= 2 && index <= 4) cell.title = "This attempt failed, so the provider returned no token usage for it.";
        if (index === 4 && call.reasoning_tokens != null) cell.title = "Reasoning tokens are part of the output tokens, not added on top.";
        row.append(cell);
      });
      tbody.append(row);
    });
    const total = document.createElement("tr");
    total.className = "usage-total-row";
    const totalCalls = Number(report.total_calls ?? calls.length);
    const reasoningTotalLabel = report.reasoning_tokens != null
      ? formatExactTokens(report.reasoning_tokens)
      : "—";
    const totalValues = [
      `Prompt total (${totalCalls} calls)`, "—",
      totalMetricLabel(report, "input"),
      totalMetricLabel(report, "output"),
      reasoningTotalLabel,
      costLabel(report) || "—",
      `${formatDuration(report.total_elapsed_ms || 0)} wall`, report.fallback_used ? "Used" : "No", "—",
    ];
    totalValues.forEach((value) => {
      const cell = document.createElement("td");
      cell.textContent = String(value);
      total.append(cell);
    });
    tbody.append(total);
    table.append(thead, tbody);
    scroller.append(table);
    panel.append(scroller);
    if (calls.some((call) => call.status === "error")) {
      const failed = document.createElement("p");
      failed.className = "usage-panel-note";
      failed.textContent = "Failed provider attempts are included in the call count. Providers may not return token usage for failed attempts.";
      panel.append(failed);
    }
  }

  function renderActivityMetrics(item, now = Date.now()) {
    const metrics = [...(item.baseMetrics || [])];
    if (item.startedAt) {
      const endAt = item.finishedAt || now;
      const duration = formatDuration(endAt - item.startedAt);
      metrics.push(item.finishedAt ? `Took ${duration}` : `Running ${duration}`);
    }
    if (metrics.length) {
      if (!item.metricsLine) {
        item.metricsLine = document.createElement("div");
        item.metricsLine.className = "activity-item-metrics";
        item.results.after(item.metricsLine);
      }
      item.metricsLine.textContent = metrics.join(" · ");
    } else if (item.metricsLine) {
      item.metricsLine.textContent = "";
    }
  }

  function refreshActivityClock(view) {
    if (!view?.startedAt) return;
    const now = view.finishedAt || Date.now();
    const duration = formatDuration(now - view.startedAt);
    if (view.activityElapsed) view.activityElapsed.textContent = `Elapsed ${duration}`;
    // Show elapsed time under every assistant message, including ordinary chat replies.
    if (view.meta) {
      const label = view.runStatusLabel || (view.finishedAt ? "Completed" : "Thinking");
      view.meta.dataset.live = view.finishedAt ? "false" : "true";
      view.meta.textContent = `${label} · ${duration}`;
    }
    view.activityItems.forEach((item) => {
      if (item.element.dataset.state === "started") renderActivityMetrics(item, now);
    });
  }

  function clearRequestWatchdogs(view) {
    if (!view) return;
    ["streamStartupTimeoutId", "chatOutputTimeoutId"].forEach((key) => {
      if (view[key]) window.clearTimeout(view[key]);
      view[key] = null;
    });
  }

  function armRequestWatchdog(view, key, timeoutMs, failureFlag) {
    if (!view) return;
    if (view[key]) window.clearTimeout(view[key]);
    view[key] = window.setTimeout(() => {
      view[key] = null;
      view[failureFlag] = true;
      if (activeController) activeController.abort();
    }, timeoutMs);
  }

  // ---- chat watchdog (begin)
  // "The model said nothing for a long time" must not fire while the agent is busy on purpose: a tool is running (a sandbox or
  // host command can take minutes) or a card is waiting for the user's OK. Any tool, activity or status event restarts the clock.
  const CHAT_SILENCE_MS = 150_000;
  function chatWatchdogPaused(view) {
    for (const card of view.toolCards ? view.toolCards.values() : []) {
      if (card.phase === "running" || card.phase === "waiting") return true;
    }
    for (const item of view.activityItems ? view.activityItems.values() : []) {
      if (item.element && item.element.dataset.state === "started") return true;
    }
    return false;
  }
  function syncChatWatchdog(view) {
    if (!view || view.firstTokenSeen || view.currentRoute !== "chat") return;
    if (chatWatchdogPaused(view)) {
      if (view.chatOutputTimeoutId) window.clearTimeout(view.chatOutputTimeoutId);
      view.chatOutputTimeoutId = null;
      return;
    }
    armRequestWatchdog(view, "chatOutputTimeoutId", CHAT_SILENCE_MS, "chatOutputTimedOut");
  }
  // ---- chat watchdog (end)

  function startActivityClock(view) {
    view.startedAt = Date.now();
    view.finishedAt = null;
    view.runStatusLabel = "Connecting to server";
    view.meta?.setAttribute("data-live", "true");
    refreshActivityClock(view);
    if (view.clockInterval) window.clearInterval(view.clockInterval);
    view.clockInterval = window.setInterval(() => refreshActivityClock(view), 1000);
  }

  function stopActivityClock(view) {
    if (!view) return;
    if (!view.finishedAt) view.finishedAt = Date.now();
    if (view.clockInterval) {
      window.clearInterval(view.clockInterval);
      view.clockInterval = null;
    }
    clearRequestWatchdogs(view);
    refreshActivityClock(view);
  }

  function updateActivitySummary(view) {
    const items = [...view.activityItems.values()];
    const searches = items.filter((item) => item.element.dataset.tool === "Tavily Search");
    const completedSearches = searches.filter((item) => item.element.dataset.state === "completed").length;
    const failedSearches = searches.filter((item) => item.element.dataset.state === "failed").length;
    const runningSearches = searches.filter((item) => item.element.dataset.state === "started").length;
    const collectedUrls = new Set();
    searches.forEach((item) => (item.resultData || []).forEach((result) => collectedUrls.add(result.url)));
    const reportedSourceCount = items.reduce((maximum, item) => Math.max(maximum, Number(item.sourceCount) || 0), 0);

    const completed = items.filter((item) => item.element.dataset.state === "completed").length;
    const failed = items.filter((item) => item.element.dataset.state === "failed").length;
    const rejected = items.filter((item) => item.element.dataset.state === "rejected").length;
    const running = items.filter((item) => item.element.dataset.state === "started").length;
    const finished = completed + failed + rejected;

    if (searches.length) {
      const finishedSearches = completedSearches + failedSearches;
      view.activityCount.textContent = `${finishedSearches}/${searches.length} searches finished${runningSearches ? ` · ${runningSearches} running` : ""}`;
      view.activitySourceCount.textContent = reportedSourceCount
        ? `${reportedSourceCount} sources collected · ${collectedUrls.size} result links previewed`
        : `${collectedUrls.size} result links previewed`;
    } else {
      view.activityCount.textContent = items.length
        ? `${finished}/${items.length} activities finished${running ? ` · ${running} running` : ""}${failed ? ` · ${failed} failed` : ""}${rejected ? ` · ${rejected} sent for revision` : ""}`
        : "Waiting for live agent events…";
      view.activitySourceCount.textContent = reportedSourceCount
        ? `${reportedSourceCount} sources collected`
        : (collectedUrls.size ? `${collectedUrls.size} result links previewed` : "");
    }
  }

  function setAgentState(element, status, label) {
    if (!element) return;
    element.dataset.state = status || "info";
    element.textContent = label || ({
      started: "WORKING", completed: "DONE", rejected: "REVISION", failed: "FAILED", info: "WAITING",
    }[status] || "UPDATE");
  }

  function resolveSubagent(event) {
    const stage = String(event.stage || "").toLowerCase();
    const title = String(event.title || "").toLowerCase();
    const tool = String(event.tool || "").toLowerCase();
    if (stage === "routing" || String(event.id) === "routing") return "main";
    if (stage === "verification" || title.includes("claim verifier")) return "verifier";
    if (title.includes("evidence gap analyst") || stage === "gap_analysis") return "gaps";
    if (stage === "revision" || title.includes("focused revision") || title.includes("revision task")) return "revision";
    if (stage === "review" || title.includes("reviewer") || title.includes("review")) return "reviewer";
    if (stage === "synthesis" || title.includes("report writer") || title.includes("report draft")) return "writer";
    if (stage === "planning" || title.includes("research planner") || title.includes("research plan")) return "planner";
    if (tool.includes("tavily") || stage === "searching" || stage === "follow_up") return "search";
    return "search";
  }

  function refreshRoster(view) {
    if (!view.roster) return;
    const groups = new Map();
    view.activityItems.forEach((item) => {
      if (!item.groupElement) return;
      const list = groups.get(item.groupName) || [];
      list.push(item.element.dataset.state);
      groups.set(item.groupName, list);
    });
    view.roster.hidden = groups.size === 0;
    view.roster.querySelectorAll(".roster-chip").forEach((chip) => {
      const states = groups.get(chip.dataset.roster);
      if (!states) { chip.dataset.state = "idle"; chip.hidden = chip.dataset.roster === "revision"; return; }
      chip.hidden = false;
      chip.dataset.state = states.includes("started") ? "running"
        : states.includes("failed") ? "failed"
        : states.includes("rejected") && (chip.dataset.roster === "reviewer" || chip.dataset.roster === "verifier") ? "revision"
        : "done";
    });
  }

  // Label for a chat answer: web sources = "Web search", a connector call without sources = "Used tools", else "Direct answer".
  function chatBadgeText(sources, toolCalls) {
    if (Array.isArray(sources) && sources.length) return "Web search";
    return Array.isArray(toolCalls) && toolCalls.length ? "Used tools" : "Direct answer";
  }

  function prettyJson(text) {
    try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return String(text || ""); }
  }

  // Chat answers that use a connected tool show one card per call (like Claude): collapsed by default, click to see
  // what was sent and what came back. Approvals update the same card, so a call is never shown twice.
  function updateToolCard(view, event) {
    if (!view?.toolCalls) return;
    const id = String(event.call_id);
    let card = view.toolCards.get(id);
    if (!card) {
      const root = document.createElement("details");
      root.className = "tool-call";
      const summary = document.createElement("summary");
      const icon = document.createElement("span");
      icon.className = "tool-call-icon";
      icon.setAttribute("aria-hidden", "true");
      const label = document.createElement("span");
      label.className = "tool-call-label";
      const server = document.createElement("span");
      server.className = "tool-call-server";
      const status = document.createElement("span");
      status.className = "tool-call-status";
      summary.append(icon, label, server, status);
      const bodyEl = document.createElement("div");
      bodyEl.className = "tool-call-body";
      const inputTitle = document.createElement("div");
      inputTitle.className = "tool-call-heading";
      inputTitle.textContent = "Input";
      const input = document.createElement("pre");
      const resultTitle = document.createElement("div");
      resultTitle.className = "tool-call-heading";
      resultTitle.textContent = "Result";
      const result = document.createElement("pre");
      bodyEl.append(inputTitle, input, resultTitle, result);
      root.append(summary, bodyEl);
      view.toolCalls.append(root);
      view.toolCalls.hidden = false;
      card = { root, icon, label, server, status, input, result, resultTitle, startedAt: Date.now(), phase: "running" };
      view.toolCards.set(id, card);
    }
    const isApproval = event.stage === "approval";
    const done = event.status === "completed";
    const failed = event.status === "failed";
    if (isApproval) {
      card.phase = event.status === "started" ? "waiting" : failed ? "denied" : "running";
      if (card.phase === "running") card.startedAt = Date.now();
    } else {
      card.phase = done ? "done" : failed ? "failed" : "running";
      if (event.status === "started" && !card.runStart) card.runStart = Date.now();
    }
    const seconds = event.seconds != null ? Number(event.seconds).toFixed(1) : ((Date.now() - (card.runStart || card.startedAt)) / 1000).toFixed(1);
    const name = String(event.tool_name || "tool");
    card.root.dataset.state = card.phase;
    card.label.textContent = card.phase === "waiting" ? `Waiting for your OK to use ${name}`
      : card.phase === "denied" ? `Did not use ${name}`
      : card.phase === "running" ? `Using ${name}…`
      : card.phase === "failed" ? `${name} failed`
      : `Used ${name}`;
    card.server.textContent = event.tool ? String(event.tool) : "";
    card.status.textContent = card.phase === "waiting" ? "needs approval"
      : card.phase === "denied" ? "not approved"
      : card.phase === "done" ? `${seconds}s` : card.phase === "failed" ? "error" : "";
    card.icon.textContent = card.phase === "done" ? "✓" : card.phase === "failed" || card.phase === "denied" ? "!" : "";
    if (event.arguments) card.input.textContent = prettyJson(event.arguments);
    if (event.preview) card.result.textContent = event.preview;
    else if (card.phase === "denied") card.result.textContent = "The call was skipped (denied or no answer).";
    card.resultTitle.hidden = card.result.hidden = !card.result.textContent;
    if (messagesElement && isNearBottom(messagesElement)) messagesElement.scrollTop = messagesElement.scrollHeight;
  }

  // Cards saved with an answer (web searches and connector calls) are drawn again when a conversation is reopened.
  function renderSavedToolCalls(view, calls) {
    if (!view?.toolCalls || !Array.isArray(calls)) return;
    calls.forEach((saved) => {
      if (!saved || !saved.call_id) return;
      const denied = saved.state === "denied";
      updateToolCard(view, {
        call_id: saved.call_id, tool_name: saved.tool_name, tool: saved.tool, arguments: saved.arguments,
        preview: saved.preview, seconds: saved.seconds,
        stage: denied ? "approval" : "searching",
        status: saved.state === "done" ? "completed" : "failed",
      });
    });
  }

  function updateActivity(view, event) {
    if (!view?.progress || !event) return;
    const followConversation = isNearBottom(messagesElement);
    const followTimeline = isNearBottom(view.activityTimeline, 32);
    if (event.call_id && view.currentRoute !== "research") {
      updateToolCard(view, event);
      if (event.approval_id) showApprovalInDock(event, String(event.status || "info"));
      return;
    }
    if (view.currentRoute === "research") view.progress.hidden = false;
    const id = String(event.id || `${event.stage || "activity"}-${event.title || "step"}`);
    const status = String(event.status || "info");
    const isResearchParent = id.startsWith("research-workflow-") || id === "workflow-complete";
    const isWorkflowError = id === "workflow-error";

    if (isResearchParent || isWorkflowError) {
      const failureBelongsToResearch = isWorkflowError && (view.currentRoute === "research" || !view.researchNode.hidden);
      if (isResearchParent || failureBelongsToResearch) view.researchNode.hidden = false;
      if (isWorkflowError && !failureBelongsToResearch) {
        setAgentState(view.mainState, "failed", "FAILED");
        view.researchNode.hidden = true;
      } else if (isWorkflowError) {
        setAgentState(view.researchState, "failed", "FAILED");
        view.researchSummary.textContent = String(event.detail || "The research workflow could not be completed.");
      } else {
        setAgentState(view.researchState, status, status === "completed" ? "DONE" : undefined);
        view.researchSummary.textContent = String(event.detail || event.title || "Research in progress.");
      }
      view.researchNode.dataset.state = isWorkflowError ? "failed" : status;
      if (event.title) view.activityCurrent.textContent = String(event.title);
      view.activityCurrent.title = String(event.detail || event.title || "");
      if (status === "started" || isWorkflowError) {
        view.activityLiveBadge.dataset.state = isWorkflowError ? "failed" : "active";
        view.activityLiveBadge.querySelector(".activity-live-label").textContent = isWorkflowError ? "FAILED" : "LIVE";
        view.activityProgress.dataset.state = isWorkflowError ? "failed" : "active";
        view.activityProgress.setAttribute("aria-valuetext", isWorkflowError ? "Stopped with an error" : "In progress");
      }
      updateActivitySummary(view);
      if (followTimeline) view.activityTimeline.scrollTop = view.activityTimeline.scrollHeight;
      if (followConversation) messagesElement.scrollTop = messagesElement.scrollHeight;
      return;
    }

    // In chat the main assistant itself calls the tools, so these steps belong to it, not to a research sub-agent.
    const groupName = view.currentRoute === "chat" ? "main" : resolveSubagent(event);
    const isMainAgentEvent = groupName === "main";
    if (!isMainAgentEvent) view.researchNode.hidden = false;
    let item = view.activityItems.get(id);
    if (!item) {
      const element = document.createElement("li");
      element.className = "activity-item";
      element.dataset.state = "info";
      const icon = document.createElement("span");
      icon.className = "activity-item-icon";
      icon.setAttribute("aria-hidden", "true");
      const content = document.createElement("div");
      content.className = "activity-item-content";
      const heading = document.createElement("div");
      heading.className = "activity-item-heading";
      const title = document.createElement("span");
      title.className = "activity-item-title";
      const tool = document.createElement("span");
      tool.className = "activity-tool";
      const state = document.createElement("span");
      state.className = "activity-item-state";
      heading.append(title, tool, state);
      const detail = document.createElement("p");
      detail.className = "activity-item-detail";
      const query = document.createElement("code");
      query.className = "activity-query";
      query.hidden = true;
      const results = document.createElement("div");
      results.className = "activity-result-links";
      content.append(heading, detail, query, results);
      element.append(icon, content);

      let targetTimeline;
      let groupElement = null;
      if (isMainAgentEvent) {
        targetTimeline = view.mainTimeline;
      } else {
        groupElement = view.subagentGroups.get(groupName);
        targetTimeline = groupElement?.querySelector(".agent-subagent-events") || view.mainTimeline;
      }
      targetTimeline.append(element);
      item = { element, icon, title, tool, state, detail, query, results, resultData: [], groupName, groupElement, baseMetrics: [], metricsLine: null };
      view.activityItems.set(id, item);
    }

    const stateLabels = { started: "RUNNING", completed: "DONE", rejected: "REVISION", failed: "FAILED", info: "UPDATE" };
    const stateIcons = { started: "◌", completed: "✓", rejected: "↻", failed: "!", info: "·" };
    item.element.dataset.state = status;
    item.element.dataset.tool = String(event.tool || item.element.dataset.tool || "");
    item.element.dataset.stage = String(event.stage || item.element.dataset.stage || "");
    if (Number.isFinite(Number(event.source_count))) item.sourceCount = Number(event.source_count);
    if (status === "started" && !item.startedAt) item.startedAt = Date.now();
    if (["completed", "rejected", "failed"].includes(status)) item.finishedAt = Date.now();
    item.title.textContent = String(event.title || "Agent activity");
    item.tool.textContent = event.tool || "";
    item.tool.hidden = !event.tool;
    item.state.textContent = stateLabels[status] || "UPDATE";
    item.icon.textContent = stateIcons[status] ?? "·";
    item.detail.textContent = String(event.detail || "");
    item.detail.hidden = !event.detail;
    if (event.approval_id) {
      // Approvals are shown in a banner above the message box, where they cannot be missed, not inside the workflow list.
      showApprovalInDock(event, status);
      item.element.dataset.attention = status === "started" ? "true" : "false";
    }
    if (event.query) {
      item.query.textContent = String(event.query);
      item.query.hidden = false;
    }
    if (Array.isArray(event.results)) {
      item.resultData = event.results.filter((result) => result && isSafeHttpUrl(result.url)).slice(0, 5);
      item.results.replaceChildren();
      item.resultData.forEach((result) => {
        const link = document.createElement("a");
        link.href = result.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = result.title || new URL(result.url).hostname;
        item.results.append(link);
      });
    }
    const metrics = [];
    if (Number.isFinite(Number(event.result_count))) metrics.push(`${Number(event.result_count)} results`);
    if (Number.isFinite(Number(event.domain_count))) metrics.push(`${Number(event.domain_count)} domains`);
    if (Number.isFinite(Number(event.question_count))) metrics.push(`${Number(event.question_count)} questions`);
    if (Number.isFinite(Number(event.query_count))) metrics.push(`${Number(event.query_count)} queries`);
    if (Number.isFinite(Number(event.source_count))) metrics.push(`${Number(event.source_count)} sources`);
    if (Number.isFinite(Number(event.word_count))) metrics.push(`${Number(event.word_count)} words`);
    if (Number.isFinite(Number(event.covered_count))) metrics.push(`${Number(event.covered_count)} questions covered`);
    if (Number.isFinite(Number(event.unanswered_count)) && Number(event.unanswered_count) > 0) metrics.push(`${Number(event.unanswered_count)} unanswered`);
    if (Number.isFinite(Number(event.follow_up_count)) && Number(event.follow_up_count) > 0) metrics.push(`${Number(event.follow_up_count)} follow-ups`);
    if (Number.isFinite(Number(event.attempt)) && Number(event.attempt) > 0) metrics.push(`attempt ${Number(event.attempt)}`);
    if (Number.isFinite(Number(event.round)) && Number(event.round) > 0) metrics.push(`round ${Number(event.round)}`);
    item.baseMetrics = metrics;
    renderActivityMetrics(item);

    if (item.groupElement) {
      if (status === "started") item.groupElement.open = true;
      const count = item.groupElement.querySelector(".agent-subagent-count");
      const groupItems = [...item.groupElement.querySelectorAll(".activity-item")];
      const finished = groupItems.filter((node) => ["completed", "failed", "rejected"].includes(node.dataset.state)).length;
      const running = groupItems.some((node) => node.dataset.state === "started");
      if (count) count.textContent = `${finished}/${groupItems.length}${running ? " · active" : ""}`;
    }

    if (isMainAgentEvent) {
      setAgentState(view.mainState, status, status === "completed" ? "DELEGATED" : undefined);
    } else {
      setAgentState(view.mainState, "completed", "DELEGATED");
      setAgentState(view.researchState, "started", "WORKING");
    }
    if (event.title) view.activityCurrent.textContent = String(event.title);
    view.activityCurrent.title = String(event.detail || event.title || "");
    if (status === "started") {
      if (!view.autoOpenedTimeline && view.activityDetails) {
        view.activityDetails.open = true;
        const summaryLabel = view.activityDetails.querySelector("summary span:first-child");
        if (summaryLabel) summaryLabel.textContent = "Hide agent workflow";
        view.autoOpenedTimeline = true;
      }
      view.activityLiveBadge.dataset.state = "active";
      view.activityLiveBadge.querySelector(".activity-live-label").textContent = "LIVE";
      view.activityProgress.dataset.state = "active";
      view.activityProgress.setAttribute("aria-valuetext", "In progress");
    }
    updateActivitySummary(view);
    refreshRoster(view);
    if (followTimeline) view.activityTimeline.scrollTop = view.activityTimeline.scrollHeight;
    if (followConversation) messagesElement.scrollTop = messagesElement.scrollHeight;
  }

  function setActivityHeadline(view, message) {
    if (!view?.activityCurrent || !message) return;
    view.activityCurrent.textContent = message;
  }

  function stopLoader(view, state) {
    if (view.activityOrb) view.activityOrb.dataset.state = state;
    view.roster?.querySelectorAll(".roster-chip").forEach((chip) => {
      if (chip.dataset.state === "running") chip.dataset.state = state === "failed" ? "failed" : state === "stopped" ? "stopped" : "done";
    });
    view.activityItems.forEach((item) => {
      if (item.element.dataset.state === "started") {
        item.finishedAt = Date.now();
        item.element.dataset.state = state === "failed" ? "failed" : state === "stopped" ? "stopped" : "completed";
        item.state.textContent = state === "failed" ? "FAILED" : state === "stopped" ? "STOPPED" : "DONE";
        item.icon.textContent = state === "failed" ? "!" : state === "stopped" ? "■" : "✓";
        renderActivityMetrics(item, item.finishedAt);
      }
    });
  }

  function completeActivity(view, data) {
    if (data.route !== "research") {
      stopLoader(view, "completed");
      stopActivityClock(view);
      view.progress.hidden = true;
      return;
    }
    updateActivity(view, {
      id: "workflow-complete",
      stage: "complete",
      title: data.route === "research" ? "Research complete" : "Answer ready",
      detail: data.route === "research"
        ? `Reviewed report ready with ${(data.sources || []).length} collected source links.`
        : `Response completed in ${((data.elapsed_ms || 0) / 1000).toFixed(1)} seconds.`,
      status: "completed",
      source_count: (data.sources || []).length,
    });
    stopLoader(view, "completed");
    stopActivityClock(view);
    view.activityLiveBadge.dataset.state = "completed";
    view.activityLiveBadge.querySelector(".activity-live-label").textContent = "COMPLETE";
    view.activityProgress.dataset.state = "completed";
    view.activityProgress.setAttribute("aria-valuenow", "100");
    view.activityProgress.setAttribute("aria-valuetext", "Complete");
    setActivityHeadline(view, data.route === "research" ? "Research complete" : "Answer ready");
    setAgentState(view.researchState, "completed", "DONE");
    refreshRoster(view);
    if (view.activityDetails) {
      view.activityDetails.open = false;
      const summaryLabel = view.activityDetails.querySelector("summary span:first-child");
      if (summaryLabel) summaryLabel.textContent = "Show agent workflow";
    }
  }

  function streamedAnything(view) {
    return Boolean(view.body.textContent.trim()) && !view.body.querySelector(".typing-dots");
  }

  function stopActivity(view) {
    stopLoader(view, "stopped");
    stopActivityClock(view);
    view.activityLiveBadge.dataset.state = "stopped";
    view.activityLiveBadge.querySelector(".activity-live-label").textContent = "STOPPED";
    view.activityProgress.dataset.state = "stopped";
    view.activityProgress.setAttribute("aria-valuetext", "Stopped by you");
    setAgentState(view.researchState, "stopped", "STOPPED");
    setActivityHeadline(view, "Stopped by you");
    refreshRoster(view);
  }

  function failActivity(view, message) {
    if (!streamedAnything(view) ) view.body.replaceChildren();
    updateActivity(view, {
      id: "workflow-error",
      stage: "complete",
      title: "Workflow stopped",
      detail: message || "The request could not be completed.",
      status: "failed",
    });
    stopLoader(view, "failed");
    stopActivityClock(view);
    view.activityLiveBadge.dataset.state = "failed";
    view.activityLiveBadge.querySelector(".activity-live-label").textContent = "FAILED";
    view.activityProgress.dataset.state = "failed";
    view.activityProgress.setAttribute("aria-valuetext", "Stopped with an error");
    setActivityHeadline(view, "Something interrupted the workflow");
  }

  function setBusy(busy) {
    isStreaming = busy;
    submitButton.hidden = busy;
    submitButton.disabled = busy;
    stopButton.hidden = !busy || !activeController;
    if (deepPill) deepPill.disabled = busy;
    if (toolsButton) toolsButton.disabled = busy;
    renderToolToggles();
    if (busy) setToolsMenuOpen(false);
    buttonLabel.textContent = "Send message";
    submitButton.setAttribute("aria-busy", String(busy));
    newChatButton.disabled = busy;
    if (newChatTopButton) newChatTopButton.disabled = busy;
    document.querySelectorAll(".history-select, .history-delete, [data-prompt], .message-edit, .message-regenerate, .message-canvas-open").forEach((button) => {
      button.disabled = busy || (button.matches(".message-edit, .message-regenerate, .message-canvas-open") && !button.closest(".chat-message")?.dataset.messageId);
    });
    if (!busy) updateEditContext();
  }

  function showError(message) {
    errorMessage.textContent = message || "Check the API server logs and try again.";
    errorPanel.hidden = false;
  }

  function clearError() {
    errorPanel.hidden = true;
    errorMessage.textContent = "";
  }

  function clearMessages() {
    messagesElement.querySelectorAll(".chat-message").forEach((message) => message.remove());
    emptyState.hidden = false;
    examples.hidden = false;
  }

  async function refreshConversations() {
    try {
      const response = await apiFetch("/api/v1/conversations", { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error("Couldn't load conversation history.");
      const conversations = await response.json();
      historyList.replaceChildren();
      historyEmpty.hidden = conversations.length > 0;

      conversations.forEach((conversation) => {
        const row = document.createElement("div");
        row.className = "history-row";
        row.dataset.conversationId = conversation.conversation_id;
        if (conversation.conversation_id === currentConversationId) row.classList.add("active");

        const select = document.createElement("button");
        select.type = "button";
        select.className = "history-select";
        select.textContent = conversation.title || "New conversation";
        select.title = conversation.title || "New conversation";
        select.addEventListener("click", () => loadConversation(conversation.conversation_id));

        const artifactsButton = document.createElement("button");
        artifactsButton.type = "button";
        artifactsButton.className = "history-artifacts";
        artifactsButton.hidden = true;
        artifactsButton.title = "Open this chat’s artifacts";
        artifactsButton.setAttribute("aria-label", `Open artifacts for ${conversation.title || "conversation"}`);
        artifactsButton.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3.5h7l4.5 4.5v12.5h-11.5zM14 3.5V8h4.5"></path></svg>';
        artifactsButton.addEventListener("click", async (event) => {
          event.preventDefault();
          event.stopPropagation();
          await loadConversation(conversation.conversation_id, { openFiles: true });
        });

        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "history-delete";
        remove.textContent = "×";
        remove.title = "Delete conversation";
        remove.setAttribute("aria-label", `Delete ${conversation.title || "conversation"}`);
        remove.addEventListener("click", async (event) => {
          event.stopPropagation();
          if (!window.confirm("Delete this conversation and its saved messages?")) return;
          const deleteResponse = await apiFetch(`/api/v1/conversations/${encodeURIComponent(conversation.conversation_id)}`, { method: "DELETE" });
          if (!deleteResponse.ok) {
            showError("Couldn't delete that conversation.");
            return;
          }
          if (currentConversationId === conversation.conversation_id) startNewChat();
          await refreshConversations();
        });
        row.append(select, artifactsButton, remove);
        historyList.append(row);
        refreshHistoryArtifactButton(conversation.conversation_id, artifactsButton);
      });
      const activeConversation = conversations.find((item) => item.conversation_id === currentConversationId);
      renderChatUsageSummary(activeConversation?.usage_summary || null);
      window.ProjectsUI?.tagChats();
    } catch (error) {
      historyEmpty.hidden = false;
      historyEmpty.textContent = error instanceof Error ? error.message : "Conversation history unavailable.";
    }
  }

  async function loadConversation(conversationId, options = {}) {
    clearError();
    try {
      if (window.matchMedia("(max-width: 760px)").matches && !options.openFiles) setSidebarCollapsed(true);
      const response = await apiFetch(`/api/v1/conversations/${encodeURIComponent(conversationId)}?limit=500`);
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(parseErrorPayload(payload, response.status));
      currentConversationId = payload.conversation_id;
      localStorage.setItem(currentConversationStorageKey, currentConversationId);
      conversationTitle.textContent = payload.title || "Conversation";
      renderChatUsageSummary(payload.usage_summary || null);
      let conversationFiles = [];
      try {
        const filesResponse = await apiFetch(`/api/v1/conversations/${encodeURIComponent(currentConversationId)}/files`);
        if (filesResponse.ok) conversationFiles = await filesResponse.json().catch(() => []);
      } catch { /* The chat itself remains usable if artifact listing is unavailable. */ }
      clearMessages();
      let lastUserQuery = "";
      (payload.messages || []).forEach((message) => {
        if (message.role === "user") lastUserQuery = message.content || "";
        const view = appendMessage(message.role, message.content, {
          sources: message.sources,
          tool_calls: message.tool_calls,
          route: message.route,
          created_at: message.created_at,
          usage: message.usage || null,
          message_id: message.id,
          attachments: message.attachments || [],
          export_markdown: message.export_markdown || message.content || "",
          export_title: message.export_title || "",
          request_id: message.request_id || null,
          conversation_id: currentConversationId,
        });
        if (message.role === "assistant") {
          renderSavedToolCalls(view, message.tool_calls);
          view.article._export = {
            markdown: message.export_markdown || message.content || "",
            sources: message.sources || [],
            title: message.export_title || lastUserQuery || payload.title || "Research report",
            conversationId: currentConversationId,
          };
          const queryTitle = String(lastUserQuery || "").replace(/\s+/g, " ").trim().slice(0, 80).toLowerCase();
          const related = conversationFiles.filter((file) =>
            String(file.title || "").replace(/\s+/g, " ").trim().slice(0, 80).toLowerCase() === queryTitle
          );
          attachStoredArtifacts(view.article, related);
        }
      });
      showEmptyState();
      renderFiles(Array.isArray(conversationFiles) ? conversationFiles : []);
      window.WorkspaceFiles?.refresh(currentConversationId);
      window.ProjectsUI?.onConversationChanged(currentConversationId);
      // Keep the content pane open when switching chats from the history list; its files
      // are refreshed from the newly selected conversation above.
      setFilesView(Boolean(options.openFiles ?? (filesViewOpen && contentPanelMode !== "canvas")));
      await refreshConversations();
      return true;
    } catch (error) {
      startNewChat();
      showError(error instanceof Error ? error.message : "Couldn't load that conversation.");
      return false;
    }
  }

  function startNewChat() {
    if (isStreaming) return;
    if (window.matchMedia("(max-width: 760px)").matches) setSidebarCollapsed(true);
    currentConversationId = null;
    localStorage.removeItem(currentConversationStorageKey);
    conversationTitle.textContent = "New chat";
    renderChatUsageSummary(null);
    clearMessages();
    clearError();
    historyList.querySelectorAll(".history-row").forEach((row) => row.classList.remove("active"));
    renderFiles([]);
    window.WorkspaceFiles?.refresh(null);
    window.ProjectsUI?.onConversationChanged(null);
    setFilesView(false);
    queryInput.focus();
  }

  function dispatchSseFrame(frame, handlers) {
    if (!frame.trim()) return;
    let eventName = "message";
    const dataLines = [];
    for (const line of frame.split(/\r?\n/)) {
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
    }
    if (!dataLines.length) return;
    let data;
    try { data = JSON.parse(dataLines.join("\n")); }
    catch { return; }
    handlers[eventName]?.(data);
  }

  async function consumeStream(response, view, streamed) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let completed = null;
    let streamError = null;
    const handlers = {
      meta: (data) => {
        if (data.conversation_id) {
          const previousConversationId = currentConversationId;
          currentConversationId = data.conversation_id;
          localStorage.setItem(currentConversationStorageKey, currentConversationId);
          if (previousConversationId !== currentConversationId) window.ProjectsUI?.onConversationChanged(currentConversationId);
        }
        if (data.request_id) setAnswerIdentity(view.article, data.request_id, data.conversation_id);
      },
      status: (data) => {
        setActivityHeadline(view, data.message || "Working…");
        syncChatWatchdog(view);
        if (view.currentRoute === "research") {
          view.runStatusLabel = data.message || "Research in progress";
          refreshActivityClock(view);
        }
      },
      activity: (data) => {
        updateActivity(view, data);
        syncChatWatchdog(view);
        if (view.currentRoute === "research" && data?.title) {
          view.runStatusLabel = data.status === "completed" ? `${data.title} complete` : data.title;
          refreshActivityClock(view);
        }
      },
      route: (data) => {
        if (view.streamStartupTimeoutId) window.clearTimeout(view.streamStartupTimeoutId);
        view.streamStartupTimeoutId = null;
        view.currentRoute = data.route;
        view.runStatusLabel = data.route === "research" ? "Research in progress" : "Waiting for model response";
        refreshActivityClock(view);
        if (data.route === "chat" && !streamed.text) syncChatWatchdog(view);
        view.progress.hidden = data.route !== "research";
        if (data.route === "research" && !streamed.text) view.body.replaceChildren();
        view.researchNode.hidden = data.route !== "research";
        setAgentState(view.mainState, data.route === "research" ? "completed" : "started", data.route === "research" ? "DELEGATED" : "WORKING");
        setActivityHeadline(view, data.route === "research" ? "Delegating to the research workflow" : "Generating your response");
      },
      heartbeat: () => {
        view.lastHeartbeatAt = Date.now();
      },
      token: (data) => {
        view.firstTokenSeen = true;
        if (view.chatOutputTimeoutId) window.clearTimeout(view.chatOutputTimeoutId);
        view.chatOutputTimeoutId = null;
        view.runStatusLabel = "Generating response";
        refreshActivityClock(view);
        const followConversation = isNearBottom(messagesElement);
        streamed.text += data.text || "";
        view.body.innerHTML = prepareAnswer(streamed.text, [], { streaming: true }).html;
        if (followConversation) messagesElement.scrollTop = messagesElement.scrollHeight;
      },
      done: (data) => {
        if (view.chatOutputTimeoutId) window.clearTimeout(view.chatOutputTimeoutId);
        view.chatOutputTimeoutId = null;
        view.runStatusLabel = "Completed";
        completed = data;
        setAnswerIdentity(view.article, data.request_id, data.conversation_id);
        renderMessageUsage(view.article, data.usage || null);
        streamed.text = data.final_response || streamed.text;
        const prepared = prepareAnswer(streamed.text || "No answer was returned.", data.sources || []);
        view.body.innerHTML = prepared.html;
        completeActivity(view, data);
        view.toolCards?.forEach((card) => {  // a call still spinning when the answer is final has ended: never leave a spinner
          if (card.phase === "running") {
            card.root.dataset.state = "done"; card.icon.textContent = "✓"; card.status.textContent = "";
            card.label.textContent = card.label.textContent.replace(/^Using (.*)…$/, "Used $1");
          } else if (card.phase === "waiting") {
            card.root.dataset.state = "denied"; card.icon.textContent = "!"; card.status.textContent = "not approved";
            card.label.textContent = card.label.textContent.replace(/^Waiting for your OK to use /, "Did not use ");
          }
        });
        const finalSources = makeSourceGrid(prepared.sources);
        view.sources.replaceWith(finalSources);
        view.sources = finalSources;
        view.article.dataset.route = data.route || "";
        if (view.routeBadge && data.route) {
          view.routeBadge.textContent = data.route === "research"
            ? (data.engine_used === "deep_partial" ? "Deep research · partial" : "Deep research")
            : chatBadgeText(data.sources, data.tool_calls);
          view.routeBadge.dataset.route = data.route;
          if (data.engine_used) view.routeBadge.dataset.engine = data.engine_used;
          if (data.engine_used === "deep_partial") {
            view.routeBadge.title = "The Deep Agent returned an incomplete result: some research questions are not fully answered.";
          }
          view.routeBadge.hidden = false;
        }
        if (view.collapseButton) view.collapseButton.hidden = false;
        setExportData(view.article, {
          markdown: data.export_markdown || streamed.text,
          sources: prepared.sources,
          title: data.export_title || data.query,
          conversationId: data.conversation_id,
        });
        autoGenerateArtifacts(view.article, data.requested_exports, data.conversation_id);
        refreshFilesForConversation(data.conversation_id);
        view.runStatusLabel = "Completed";
        view.meta.dataset.live = "false";
        view.meta.textContent = `Completed in ${formatDuration(data.elapsed_ms != null ? data.elapsed_ms : (view.finishedAt - view.startedAt))}`;
      },
      error: (data) => {
        if (view.streamStartupTimeoutId) window.clearTimeout(view.streamStartupTimeoutId);
        if (view.chatOutputTimeoutId) window.clearTimeout(view.chatOutputTimeoutId);
        view.streamStartupTimeoutId = null;
        view.chatOutputTimeoutId = null;
        streamError = data.message || "The agent could not complete this request.";
      },
    };

    // Avoid an endless spinner if the API connects but never emits the first route/status event.
    armRequestWatchdog(view, "streamStartupTimeoutId", 90_000, "streamStartupTimedOut");
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() || "";
      frames.forEach((frame) => dispatchSseFrame(frame, handlers));
    }
    buffer += decoder.decode();
    if (buffer.trim()) dispatchSseFrame(buffer, handlers);
    if (streamError) throw new Error(streamError);
    if (!completed) throw new Error("The connection ended before the agent returned a final response.");
    return completed;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (isStreaming) return;
    const query = queryInput.value.trim();
    if (!query) {
      queryInput.focus();
      return;
    }

    const attachmentCount = window.AttachmentsUI?.count() || 0;
    if (attachmentCount && deepMode) {
      showError("Files can be attached in normal chat, not in Deep research. Turn off Deep research or remove the files.");
      return;
    }
    if (attachmentCount && pendingEdit) {
      showError("Files cannot be added while editing an earlier question. Remove them, or send a new message.");
      return;
    }
    clearError();
    const editTarget = pendingEdit;
    const editConversationId = currentConversationId;
    let view = null;
    const streamed = { text: "" };
    let connectionTimedOut = false;
    let connectionTimeoutId = null;
    stoppedByUser = false;
    setBusy(true);

    try {
      if (editTarget) {
        if (!editConversationId) throw new Error("This saved message is no longer attached to an active conversation.");
        const editResponse = await apiFetch(
          `/api/v1/conversations/${encodeURIComponent(editConversationId)}/messages/${encodeURIComponent(editTarget.messageId)}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({ content: query }),
          },
        );
        if (!editResponse.ok) {
          const payload = await editResponse.json().catch(() => ({}));
          throw new Error(parseErrorPayload(payload, editResponse.status));
        }
        pendingEdit = null;
        updateEditContext();
        const reloaded = await loadConversation(editConversationId);
        if (!reloaded || currentConversationId !== editConversationId) {
          throw new Error("The edited conversation could not be reloaded. Your saved history was not sent again.");
        }
      } else {
        appendMessage("user", query, { attachments: window.AttachmentsUI?.info() || [] });
      }

      view = appendMessage("assistant", "", { streaming: true });
      startActivityClock(view);
      queryInput.value = "";
      queryInput.style.height = "auto";
      activeController = new AbortController();
      stopButton.hidden = false;

      const body = {
        query,
        research_mode: deepMode ? "deep" : "chat",
        think: effectiveThinkMode(),
      };
      if (currentConversationId) body.conversation_id = currentConversationId;
      const outgoingAttachments = window.AttachmentsUI?.peek() || [];
      if (outgoingAttachments.length) body.attachments = outgoingAttachments;
      // Stop loading when the HTTP stream never begins.
      connectionTimeoutId = window.setTimeout(() => {
        connectionTimedOut = true;
        if (activeController) activeController.abort();
      }, 45_000);
      const response = await apiFetch("/api/v1/agent/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        body: JSON.stringify(body),
        signal: activeController.signal,
      });
      if (connectionTimeoutId) window.clearTimeout(connectionTimeoutId);
      connectionTimeoutId = null;
      if (response.ok) window.AttachmentsUI?.clear();   // kept on a failed request so the user can retry
      view.runStatusLabel = "Connected; waiting for agent";
      refreshActivityClock(view);
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        if (response.status === 428) openKeysDialog(parseErrorPayload(payload, response.status));
        throw new Error(parseErrorPayload(payload, response.status));
      }
      const result = await consumeStream(response, view, streamed);
      if (result.conversation_id) {
        currentConversationId = result.conversation_id;
        localStorage.setItem(currentConversationStorageKey, currentConversationId);
      }
      conversationTitle.textContent = query.length > 58 ? `${query.slice(0, 55)}…` : query;
      await bindLatestMessageIds(result.request_id);
      await refreshConversations();
    } catch (error) {
      if (!view) {
        showError(error instanceof Error ? error.message : "The message could not be updated.");
        return;
      }
      if (stoppedByUser || (error?.name === "AbortError" && !connectionTimedOut && !view.streamStartupTimedOut && !view.chatOutputTimedOut)) {
        view.runStatusLabel = "Stopped";
        stopActivityClock(view);
        view.toolCards?.forEach((card) => {  // a call still spinning when you pressed Stop did not finish: show it as stopped
          if (card.phase === "running" || card.phase === "waiting") {
            card.phase = "stopped";
            card.root.dataset.state = "stopped"; card.icon.textContent = "■"; card.status.textContent = "stopped";
            card.label.textContent = card.label.textContent.replace(/^Using (.*)…$/, "Stopped $1").replace(/^Waiting for your OK to use /, "Stopped ");
          }
        });
        if (view.collapseButton) view.collapseButton.hidden = false;
        if (view.body.querySelector(".typing-dots")) view.body.replaceChildren();
        if (view.currentRoute === "research" || !view.progress.hidden) stopActivity(view);
        if (streamed.text.trim()) {
          view.body.innerHTML = prepareAnswer(streamed.text, [], { streaming: true }).html;
        } else {
          view.body.innerHTML = '<p class="stopped-note">Response stopped.</p>';
        }
        view.meta.dataset.live = "false";
        view.meta.textContent = `Stopped after ${formatDuration(view.finishedAt - view.startedAt)}`;
        renderMessageUsage(view.article, null);
        // The server persists a stopped turn while unwinding the cancelled stream. Rebind its
        // message IDs after that write so the question can still be edited or regenerated.
        window.setTimeout(() => bindLatestMessageIds(view.article.dataset.requestId), 900);
        window.setTimeout(refreshConversations, 700);
      } else {
        let message = error instanceof Error ? error.message : "An unexpected error occurred.";
        if (connectionTimedOut) {
          message = "The API server did not start the response within 45 seconds. Check the Uvicorn terminal for a server or configuration error, then restart the API.";
        } else if (view.streamStartupTimedOut) {
          message = "The stream connected, but the agent did not start routing the request within 90 seconds. Check the API server logs and your model/API-key configuration.";
        } else if (view.chatOutputTimedOut) {
          message = "The agent showed no progress for 150 seconds (no answer text and no tool activity). Check the model ID, API key, and API server logs.";
        }
        view.runStatusLabel = "Failed";
        if (view.collapseButton) view.collapseButton.hidden = false;
        failActivity(view, message);
        view.meta.dataset.live = "false";
        view.meta.textContent = `Failed after ${formatDuration(view.finishedAt - view.startedAt)}`;
        renderMessageUsage(view.article, null);
        showError(message);
      }
    } finally {
      if (connectionTimeoutId) window.clearTimeout(connectionTimeoutId);
      if (view) clearRequestWatchdogs(view);
      activeController = null;
      setBusy(false);
      updateEditContext();
      queryInput.style.height = "auto";
      queryInput.focus();
      messagesElement.scrollTop = messagesElement.scrollHeight;
    }
  });

  document.querySelectorAll("[data-prompt]").forEach((button) => {
    button.addEventListener("click", () => {
      queryInput.value = button.dataset.prompt || "";
      queryInput.focus();
    });
  });

  cancelEditButton?.addEventListener("click", () => {
    pendingEdit = null;
    queryInput.value = "";
    queryInput.style.height = "auto";
    updateEditContext();
    queryInput.focus();
  });

  function stopGeneration() {
    if (!isStreaming || !activeController) return;
    stoppedByUser = true;
    activeController.abort();
  }
  stopButton.addEventListener("click", stopGeneration);
  if (toolsButton && toolsMenu) {
    toolsButton.addEventListener("click", () => setToolsMenuOpen(!toolsMenuIsOpen()));
    document.addEventListener("click", (event) => {
      if (toolsMenuIsOpen() && !toolsMenu.contains(event.target) && !toolsButton.contains(event.target)) setToolsMenuOpen(false);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && toolsMenuIsOpen()) {
        setToolsMenuOpen(false);
        toolsButton.focus();
      }
    });
  }
  renderToolToggles();
  if (thinkToggle) {
    thinkToggle.addEventListener("click", () => {
      if (deepMode) return; // Research already enables it for this request.
      thinkMode = !thinkMode;
      try { window.localStorage.setItem("research-agent-think-mode", thinkMode ? "1" : "0"); } catch { /* ignore */ }
      renderToolToggles();
    });
  }
  if (deepToggle) {
    deepToggle.addEventListener("click", () => {
      deepMode = !deepMode;
      try { window.localStorage.setItem("research-agent-deep-mode", deepMode ? "1" : "0"); } catch { /* ignore */ }
      renderToolToggles();
    });
  }
  if (deepPill) {
    deepPill.addEventListener("click", () => {
      deepMode = false;
      try { window.localStorage.setItem("research-agent-deep-mode", "0"); } catch { /* ignore */ }
      renderToolToggles();
      queryInput.focus();
    });
  }


  newChatButton.addEventListener("click", startNewChat);
  newChatTopButton?.addEventListener("click", startNewChat);
  sidebarToggle.addEventListener("click", () => {
    const collapsed = appShell.classList.contains("sidebar-collapsed");
    setSidebarCollapsed(!collapsed);
  });
  sidebarBackdrop.addEventListener("click", () => setSidebarCollapsed(true));
  dismissErrorButton.addEventListener("click", clearError);

  function setSidebarCollapsed(collapsed, persist = true) {
    appShell.classList.toggle("sidebar-collapsed", collapsed);
    sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
    sidebarToggle.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Collapse sidebar");
    document.body.classList.toggle("sidebar-drawer-open", !collapsed && window.matchMedia("(max-width: 760px)").matches);
    if (persist) localStorage.setItem(sidebarStorageKey, String(collapsed));
  }

  function applyTheme(theme, persist = true) {
    const allowedTheme = ["system", "light", "dark"].includes(theme) ? theme : "system";
    document.documentElement.dataset.theme = allowedTheme;
    document.querySelectorAll("[data-theme-choice]").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.themeChoice === allowedTheme));
    });
    if (persist) localStorage.setItem(themeStorageKey, allowedTheme);
  }

  document.querySelectorAll("[data-theme-choice]").forEach((button) => {
    button.addEventListener("click", () => {
      applyTheme(button.dataset.themeChoice);
      if (appMenu) appMenu.open = false;
    });
  });
  document.addEventListener("click", (event) => {
    if (appMenu?.open && !appMenu.contains(event.target)) appMenu.open = false;
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      if (isStreaming && !(appMenu && appMenu.open) && !keysDialog.open && !artifactDialog.open && !document.querySelector("#memory-dialog")?.open) stopGeneration();
      if (appMenu) appMenu.open = false;
      if (window.matchMedia("(max-width: 760px)").matches) setSidebarCollapsed(true);
    }
  });
  queryInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!isStreaming) form.requestSubmit();
    }
  });
  queryInput.addEventListener("input", () => {
    queryInput.style.height = "auto";
    queryInput.style.height = `${Math.min(queryInput.scrollHeight, 240)}px`;
  });
  document.querySelectorAll(".activity-details").forEach((details) => {
    details.addEventListener("toggle", () => {
      const label = details.querySelector("summary span:first-child");
      if (label) label.textContent = details.open ? "Hide activity details" : "Show activity details";
    });
  });
  window.matchMedia("(max-width: 760px)").addEventListener?.("change", (event) => {
    const saved = localStorage.getItem(sidebarStorageKey);
    setSidebarCollapsed(saved === null ? event.matches : saved === "true", false);
  });

  authToggle.addEventListener("click", () => {
    setAuthMode(authMode === "login" ? "register" : "login");
  });

  [authEmail, authPassword].forEach((field) => field.addEventListener("input", () => {
    if (!authMessage.hidden) {
      authMessage.textContent = "";
      authMessage.hidden = true;
      authMessage.dataset.kind = "";
    }
  }));

  authPasswordToggle?.addEventListener("click", () => {
    authPassword.type = authPassword.type === "password" ? "text" : "password";
    updatePasswordToggle();
    authPassword.focus();
  });

  authForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!authForm.reportValidity() || authSubmit.disabled) return;

    const email = authEmail.value.trim().toLowerCase();
    const password = authPassword.value;
    const creatingAccount = authMode === "register";
    authSubmit.disabled = true;
    authSubmit.textContent = creatingAccount ? "Creating your account…" : "Signing you in…";
    authMessage.hidden = true;

    try {
      if (creatingAccount) {
        const registerResponse = await fetch("/api/v1/auth/register", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ email, password }),
          credentials: "same-origin",
        });
        const registerPayload = await registerResponse.json().catch(() => ({}));
        if (!registerResponse.ok) throw new Error(parseErrorPayload(registerPayload, registerResponse.status));
      }

      const loginResponse = await fetch("/api/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ email, password }),
        credentials: "same-origin",
        cache: "no-store",
      });
      const loginPayload = await loginResponse.json().catch(() => ({}));
      if (!loginResponse.ok) throw new Error(parseErrorPayload(loginPayload, loginResponse.status));
      if (!loginPayload.access_token) throw new Error("The server didn't start a session. Please try again.");

      const previousEmail = localStorage.getItem(lastAccountEmailStorageKey) || "";
      const signedInEmail = loginPayload.user?.email || email;
      if (previousEmail && previousEmail.toLowerCase() !== signedInEmail.toLowerCase()) {
        currentConversationId = null;
        localStorage.removeItem(currentConversationStorageKey);
      } else {
        currentConversationId = localStorage.getItem(currentConversationStorageKey);
      }
      accessToken = loginPayload.access_token;
      localStorage.setItem(accountEmailStorageKey, signedInEmail);
      localStorage.setItem(lastAccountEmailStorageKey, signedInEmail);
      sessionStorage.removeItem(legacyAccessTokenStorageKey);
      sessionStorage.removeItem("researchAgent.accountEmail");
      authPassword.value = "";
      authPassword.type = "password";
      updatePasswordToggle();
      showAuthenticatedWorkspace(signedInEmail);
      await refreshConversations();
      if (currentConversationId) await loadConversation(currentConversationId);
      else showEmptyState();
      showToast(
        creatingAccount ? "Your account is ready. Welcome to Research Agent!" : "Welcome back. Your workspace is ready.",
        "success",
      );
    } catch (error) {
      authMessage.textContent = error instanceof TypeError
        ? "We couldn't reach the sign-in service. Check your connection and try again."
        : error instanceof Error ? error.message : "We couldn't sign you in. Please try again.";
      authMessage.dataset.kind = "error";
      authMessage.hidden = false;
    } finally {
      authSubmit.disabled = false;
      authSubmit.textContent = authMode === "login" ? "Sign in" : "Create account";
    }
  });

  logoutButton.addEventListener("click", async () => {
    logoutButton.disabled = true;
    try {
      const response = await fetch("/api/v1/auth/logout", {
        method: "POST",
        headers: { Accept: "application/json" },
        credentials: "same-origin",
        cache: "no-store",
      });
      if (!response.ok) throw new Error("Sign-out request failed.");
      accessToken = null;
      sessionStorage.removeItem(legacyAccessTokenStorageKey);
      localStorage.removeItem(accountEmailStorageKey);
      showAuthScreen("You've been signed out securely.", { forgetIdentity: true });
    } catch {
      showToast("We couldn't reach the sign-out service. You're still signed in; please try again when the connection is back.", "error", 6000);
    } finally {
      logoutButton.disabled = false;
      const accountMenu = document.querySelector("#app-menu");
      if (accountMenu) accountMenu.open = false;
    }
  });

  // ── Per-conversation content panel ─────────────────────────────────────────
  const FORMAT_LABELS = { pdf: "PDF", docx: "DOCX", pptx: "PPTX", csv: "CSV", md: "MD" };

  function syncContentPanelChrome(open) {
    workspace?.classList.toggle("content-open", Boolean(open));
    workspace?.classList.toggle("canvas-open", Boolean(open) && contentPanelMode === "canvas");
    if (contentSidebar) contentSidebar.hidden = !open;
    if (filesBackButton) filesBackButton.hidden = !open;
    if (conversationFilesToggle) {
      conversationFilesToggle.setAttribute("aria-expanded", String(Boolean(open)));
      conversationFilesToggle.classList.toggle("is-active", Boolean(open));
    }
    if (contentPanelBackdrop) contentPanelBackdrop.setAttribute("aria-hidden", String(!open));
  }

  function setFilesView(open) {
    filesViewOpen = Boolean(open);
    contentPanelMode = "files";
    activeCanvasArticle = null;
    syncContentPanelChrome(filesViewOpen);
    if (sidebarTitle) sidebarTitle.textContent = "Content";
    if (filesBackButton) filesBackButton.setAttribute("aria-label", "Close content panel");
    if (reportCanvas) reportCanvas.hidden = true;
    document.querySelector(".content-sidebar-section-title")?.toggleAttribute("hidden", !filesViewOpen);
    if (filesList) filesList.hidden = !filesViewOpen || !filesList.children.length;
    if (filesEmpty) filesEmpty.hidden = !filesViewOpen || (filesList.children.length + workspaceFileCount) > 0;
    const footnote = document.querySelector(".content-sidebar-footnote");
    if (footnote) footnote.hidden = !filesViewOpen;
    if (contentSidebarSubtitle) {
      contentSidebarSubtitle.textContent = currentConversationId
        ? "Files generated in this chat"
        : "Files generated in the current conversation";
    }
    if (conversationFilesToggle) {
      conversationFilesToggle.title = filesViewOpen ? "Close files panel" : "Files in this chat";
    }
  }

  function setCanvasMode(mode) {
    const previewing = mode === "preview";
    if (canvasEditor) canvasEditor.hidden = previewing;
    if (canvasPreview) canvasPreview.hidden = !previewing;
    if (canvasEditMode) canvasEditMode.setAttribute("aria-pressed", String(!previewing));
    if (canvasPreviewMode) canvasPreviewMode.setAttribute("aria-pressed", String(previewing));
    if (previewing && activeCanvasArticle && canvasPreview) {
      const data = activeCanvasArticle._export || {};
      canvasPreview.innerHTML = prepareAnswer(canvasEditor?.value || data.markdown || "", data.sources || []).html;
    }
  }

  function openReportCanvas(article) {
    if (!article || article.dataset.role !== "assistant") return;
    const data = article._export || {};
    const markdown = String(data.markdown || article.querySelector(".message-body")?.innerText || "").trim();
    if (!markdown) {
      showToast("There is no report content to open in the canvas yet.", "info");
      return;
    }
    activeCanvasArticle = article;
    filesViewOpen = true;
    contentPanelMode = "canvas";
    syncContentPanelChrome(true);
    if (sidebarTitle) sidebarTitle.textContent = "Artifact canvas";
    if (filesBackButton) filesBackButton.setAttribute("aria-label", "Close artifact canvas");
    if (contentSidebarSubtitle) contentSidebarSubtitle.textContent = data.title || "Edit, preview and export this report";
    document.querySelector(".content-sidebar-section-title")?.toggleAttribute("hidden", true);
    if (filesList) filesList.hidden = true;
    if (filesEmpty) filesEmpty.hidden = true;
    const footnote = document.querySelector(".content-sidebar-footnote");
    if (footnote) footnote.hidden = true;
    if (reportCanvas) reportCanvas.hidden = false;
    if (canvasEditor) canvasEditor.value = markdown;
    if (canvasStatus) canvasStatus.textContent = "Edit your report, then save it to this conversation or export it.";
    setCanvasMode("edit");
    canvasEditor?.focus();
  }

  async function saveCanvasReport() {
    const article = activeCanvasArticle;
    const markdown = String(canvasEditor?.value || "").trim();
    if (!article || !markdown) {
      if (canvasStatus) canvasStatus.textContent = "The report cannot be empty.";
      return;
    }
    const messageId = article.dataset.messageId;
    const conversationId = article.dataset.conversationId || currentConversationId;
    if (!messageId || !conversationId) {
      if (canvasStatus) canvasStatus.textContent = "This answer is not saved yet. Wait for the response to finish, then try again.";
      return;
    }
    canvasSaveButton.disabled = true;
    const original = canvasSaveButton.textContent;
    canvasSaveButton.textContent = "Saving…";
    try {
      const response = await apiFetch(
        `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ content: markdown }),
        },
      );
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(parseErrorPayload(payload, response.status));
      }
      const data = article._export || {};
      const prepared = prepareAnswer(markdown, data.sources || []);
      article.querySelector(".message-body").innerHTML = prepared.html;
      const currentSources = article.querySelector(".message-source-details");
      const nextSources = makeSourceGrid(prepared.sources);
      if (currentSources) currentSources.replaceWith(nextSources);
      article._export = { ...data, markdown, conversationId };
      article._artifacts = new Map();
      if (article._artifactContainer) {
        article._artifactContainer.replaceChildren();
        article._artifactContainer.hidden = true;
      }
      setCanvasMode("preview");
      if (canvasStatus) canvasStatus.textContent = "Saved to this conversation. You can now download the updated PDF or Word report.";
      showToast("Report changes saved.", "success", 2400);
      await refreshConversations();
    } catch (error) {
      if (canvasStatus) canvasStatus.textContent = error instanceof Error ? error.message : "Could not save the report.";
    } finally {
      canvasSaveButton.disabled = false;
      canvasSaveButton.textContent = original;
    }
  }

  async function downloadCanvasReport(format, button) {
    const article = activeCanvasArticle;
    const markdown = String(canvasEditor?.value || "").trim();
    if (!article || !markdown) return;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "Preparing…";
    try {
      const data = article._export || {};
      article._export = { ...data, markdown, conversationId: article.dataset.conversationId || currentConversationId };
      article._artifacts = article._artifacts instanceof Map ? article._artifacts : new Map();
      // A canvas export must use the current editor contents, not a previously cached file.
      const previous = article._artifacts.get(format);
      if (previous?.card) previous.card.remove();
      article._artifacts.delete(format);
      const artifact = await generateArtifact(article, format, article._export.conversationId);
      await downloadArtifact(artifact);
      if (canvasStatus) canvasStatus.textContent = `${FORMAT_NAMES[format]} download is ready.`;
    } catch (error) {
      if (canvasStatus) canvasStatus.textContent = error instanceof Error ? error.message : "Could not export this report.";
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  }

  canvasEditMode?.addEventListener("click", () => setCanvasMode("edit"));
  canvasPreviewMode?.addEventListener("click", () => setCanvasMode("preview"));
  canvasEditor?.addEventListener("input", () => {
    if (activeCanvasArticle && canvasStatus) canvasStatus.textContent = "Unsaved edits. Press Save to update this conversation.";
  });
  canvasSaveButton?.addEventListener("click", saveCanvasReport);
  canvasDownloadPdf?.addEventListener("click", () => downloadCanvasReport("pdf", canvasDownloadPdf));
  canvasDownloadDocx?.addEventListener("click", () => downloadCanvasReport("docx", canvasDownloadDocx));

  async function getConversationFiles(conversationId) {
    if (!conversationId || !accessToken) return [];
    try {
      const response = await apiFetch(`/api/v1/conversations/${encodeURIComponent(conversationId)}/files`);
      if (!response.ok) return [];
      const files = await response.json().catch(() => []);
      return Array.isArray(files) ? files : [];
    } catch {
      return [];
    }
  }

  function syncHistoryArtifactButton(conversationId, files) {
    const row = [...historyList.querySelectorAll(".history-row")]
      .find((item) => item.dataset.conversationId === conversationId);
    const button = row?.querySelector(".history-artifacts");
    if (!button) return;
    const count = Array.isArray(files) ? files.length : 0;
    button.hidden = count === 0;
    button.title = count ? `Open ${count} artifact${count === 1 ? "" : "s"}` : "No artifacts in this chat";
    button.setAttribute("aria-label", `Open ${count} artifact${count === 1 ? "" : "s"} for this chat`);
  }

  async function refreshHistoryArtifactButton(conversationId, button) {
    const files = await getConversationFiles(conversationId);
    if (!button.isConnected) return;
    button.hidden = files.length === 0;
    button.title = files.length ? `Open ${files.length} artifact${files.length === 1 ? "" : "s"}` : "No artifacts in this chat";
    button.setAttribute("aria-label", `Open ${files.length} artifact${files.length === 1 ? "" : "s"} for this chat`);
  }

  function renderFiles(files) {
    filesList.replaceChildren();
    const safeFiles = Array.isArray(files) ? files : [];
    lastExportFiles = safeFiles;
    safeFiles.forEach((file) => {
      const row = document.createElement("div");
      row.className = "file-row";
      const when = new Date(file.created_at);
      const filename = file.filename || `research-report.${file.format || "md"}`;
      row.innerHTML = `
        <button type="button" class="file-open" title="Preview ${escapeHtml(filename)}">
          <span class="file-badge" data-format="${escapeHtml(file.format)}">${escapeHtml(FORMAT_LABELS[file.format] || file.format)}</span>
          <span class="file-main">
            <span class="file-name">${escapeHtml(filename)}</span>
            <span class="file-time">${Number.isNaN(when.getTime()) ? "Saved file" : escapeHtml(when.toLocaleString([], { dateStyle: "medium", timeStyle: "short" }))}</span>
          </span>
        </button>
        <div class="file-row-actions">
          <button type="button" class="file-download" aria-label="Download ${escapeHtml(filename)}" title="Download file">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5v11M7.5 10.5 12 15l4.5-4.5M5 19.5h14"></path></svg>
          </button>
          <button type="button" class="file-delete" aria-label="Remove ${escapeHtml(filename)} from this list" title="Remove file">×</button>
        </div>`;
      row.querySelector(".file-open").addEventListener("click", () => openStoredFile(file));
      row.querySelector(".file-download").addEventListener("click", async (event) => {
        const button = event.currentTarget;
        button.disabled = true;
        try {
          await downloadArtifact({
            ...file,
            fileId: file.id,
            title: file.title || filename,
            filename,
            status: "ready",
          });
        } catch (error) {
          showError(error instanceof Error ? error.message : "Could not download this file.");
        } finally {
          button.disabled = false;
        }
      });
      row.querySelector(".file-delete").addEventListener("click", async (event) => {
        const button = event.currentTarget;
        const confirmed = await confirmFileRemoval(filename);
        if (!confirmed) return;
        button.disabled = true;
        try {
          const response = await apiFetch(`/api/v1/files/${encodeURIComponent(file.id)}`, { method: "DELETE" });
          if (response.ok) {
            removeArtifactCardForSavedFile(file);
            await refreshFilesForConversation(currentConversationId);
            showToast(`“${filename}” was removed. Your conversation and message text are unchanged.`, "success");
          } else if (response.status === 404) {
            removeArtifactCardForSavedFile(file);
            await refreshFilesForConversation(currentConversationId);
            showToast("This saved file was already removed.", "info");
          } else {
            const payload = await response.json().catch(() => ({}));
            showError(parseErrorPayload(payload, response.status));
          }
        } catch (error) {
          showError(error instanceof Error ? error.message : "Could not remove this file. Please try again.");
        } finally {
          button.disabled = false;
        }
      });
      filesList.append(row);
    });
    const count = safeFiles.length + workspaceFileCount;
    if (contentFileTotal) contentFileTotal.textContent = String(safeFiles.length);
    if (conversationFilesCount) {
      conversationFilesCount.textContent = String(count);
      conversationFilesCount.hidden = count === 0;
    }
    if (conversationFilesToggle) {
      // The header control is shown only when the selected conversation has saved files.
      conversationFilesToggle.hidden = count === 0;
      conversationFilesToggle.title = count
        ? `${count} file${count === 1 ? "" : "s"} in this chat`
        : "Files in this chat";
      conversationFilesToggle.setAttribute("aria-label", count
        ? `Open ${count} file${count === 1 ? "" : "s"} for this chat`
        : "Open files for this chat");
    }
    if (filesEmpty) filesEmpty.hidden = !filesViewOpen || count > 0;
    syncHistoryArtifactButton(currentConversationId, safeFiles);
    // Avoid leaving an empty files panel open, but do not close an active report canvas.
    if (contentPanelMode !== "canvas") setFilesView(count > 0 && filesViewOpen);
  }

  async function refreshFilesForConversation(conversationId) {
    window.WorkspaceFiles?.refresh(conversationId);   // the assistant's own files (workspace.js)
    if (!accessToken || !conversationId) {
      if (!conversationId || conversationId === currentConversationId) renderFiles([]);
      return;
    }
    const requestedFor = conversationId;
    try {
      const response = await apiFetch(`/api/v1/conversations/${encodeURIComponent(requestedFor)}/files`);
      if (!response.ok) {
        if (requestedFor === currentConversationId) renderFiles([]);
        return;
      }
      const files = await response.json().catch(() => []);
      if (requestedFor === currentConversationId) renderFiles(Array.isArray(files) ? files : []);
    } catch {
      if (requestedFor === currentConversationId) renderFiles([]);
    }
  }

  async function refreshFiles() {
    return refreshFilesForConversation(currentConversationId);
  }

  filesBackButton?.addEventListener("click", () => setFilesView(false));
  conversationFilesToggle?.addEventListener("click", async () => {
    const shouldOpen = contentPanelMode === "canvas" ? true : !filesViewOpen;
    setFilesView(shouldOpen);
    if (shouldOpen) await refreshFilesForConversation(currentConversationId);
  });
  contentPanelBackdrop?.addEventListener("click", () => setFilesView(false));

  function removeArtifactCardForSavedFile(file) {
    messagesElement.querySelectorAll(".chat-message").forEach((article) => {
      const artifacts = article._artifacts;
      if (!(artifacts instanceof Map)) return;
      for (const [format, artifact] of artifacts) {
        const sameSavedFile = artifact.fileId === file.id || (
          artifact.format === file.format &&
          artifact.filename === file.filename &&
          (!artifact.conversationId || artifact.conversationId === currentConversationId)
        );
        if (!sameSavedFile) continue;
        artifact.card?.remove();
        artifacts.delete(format);
      }
      if (artifacts.size === 0 && article._artifactContainer) {
        article._artifactContainer.hidden = true;
      }
    });
  }

  function confirmFileRemoval(filename) {
    if (!fileDeleteDialog || !fileDeleteName || !fileDeleteConfirm || !fileDeleteCancel) {
      return Promise.resolve(window.confirm(`Remove “${filename}” from this chat’s saved files? Your conversation and messages will remain.`));
    }
    fileDeleteName.textContent = filename;
    fileDeleteDialog.returnValue = "cancel";
    fileDeleteDialog.showModal();
    return new Promise((resolve) => {
      fileDeleteDialog.addEventListener("close", () => {
        resolve(fileDeleteDialog.returnValue === "confirm");
      }, { once: true });
    });
  }

  fileDeleteCancel?.addEventListener("click", () => {
    if (fileDeleteDialog?.open) fileDeleteDialog.close("cancel");
  });
  fileDeleteConfirm?.addEventListener("click", () => {
    if (fileDeleteDialog?.open) fileDeleteDialog.close("confirm");
  });

  function clearArtifactPreview() {
    if (activePreviewUrl) URL.revokeObjectURL(activePreviewUrl);
    activePreviewUrl = null;
    activeArtifact = null;
    artifactPreview.replaceChildren();
  }

  artifactDialogClose.addEventListener("click", () => artifactDialog.close());
  artifactDialog.addEventListener("close", clearArtifactPreview);
  artifactDialogDownload.addEventListener("click", async () => {
    if (!activeArtifact) return;
    artifactDialogDownload.disabled = true;
    const original = artifactDialogDownload.textContent;
    artifactDialogDownload.textContent = "Preparing…";
    try {
      await downloadArtifact(activeArtifact);
    } catch (error) {
      showError(error instanceof Error ? error.message : "Could not download the file.");
    } finally {
      artifactDialogDownload.disabled = false;
      artifactDialogDownload.textContent = original;
    }
  });

  // ── API keys (bring your own key) ─────────────────────────────────────────────
  function setKeysMessage(text, kind = "info") {
    keysMessage.textContent = text || "";
    keysMessage.dataset.kind = kind;
    keysMessage.hidden = !text;
  }

  function renderKeys(data) {
    keysFallback.hidden = !data.server_fallback_enabled;
    keysFallback.textContent = data.server_fallback_enabled
      ? "Optional: if you don't add a key, the shared server key is used instead."
      : "";
    keysList.replaceChildren();
    data.providers.forEach((item) => {
      const row = document.createElement("form");
      row.className = "key-row";
      row.noValidate = true;
      row.dataset.provider = item.provider;
      const status = item.configured ? `Connected · ${item.hint || "••••"}` : "Not set";
      row.innerHTML = `
        <div class="key-row-head">
          <span class="key-name">${escapeHtml(item.label)}</span>
          <span class="key-badge ${item.required ? "required" : ""}">${item.required ? "Required" : "Optional fallback"}</span>
          <span class="key-status" data-connected="${item.configured}">${escapeHtml(status)}</span>
        </div>
        <div class="key-row-inputs">
          <input type="password" name="api_key" autocomplete="off" spellcheck="false" maxlength="512"
                 placeholder="${item.configured ? "Paste a new key to replace" : "Paste your API key"}"
                 aria-label="${escapeHtml(item.label)} API key">
          <button type="submit" class="key-save">Save</button>
          ${item.configured ? '<button type="button" class="key-remove">Remove</button>' : ""}
        </div>`;
      keysList.append(row);
    });
  }

  async function loadKeys() {
    setKeysMessage("");
    try {
      const response = await apiFetch("/api/v1/settings/api-keys", { headers: { Accept: "application/json" } });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(parseErrorPayload(payload, response.status));
      renderKeys(payload);
    } catch (error) {
      setKeysMessage(error instanceof Error ? error.message : "Could not load your API keys.", "error");
    }
  }

  function openKeysDialog(message = "") {
    if (appMenu) appMenu.open = false;
    if (!keysDialog.open) keysDialog.showModal();
    loadKeys().then(() => { if (message) setKeysMessage(message, "error"); });
  }

  // ── Memory: what the assistant remembers about you in every chat ──────────────────────────────
  const memoryDialog = document.querySelector("#memory-dialog");
  const memoryList = document.querySelector("#memory-list");
  const memoryForm = document.querySelector("#memory-form");
  const memoryInput = document.querySelector("#memory-input");
  const memoryClear = document.querySelector("#memory-clear");
  const memoryMessage = document.querySelector("#memory-message");

  function setMemoryMessage(text, kind = "info") {
    memoryMessage.hidden = !text;
    memoryMessage.textContent = text || "";
    memoryMessage.dataset.kind = kind;
  }

  function renderMemories(payload) {
    memoryList.replaceChildren();
    const items = Array.isArray(payload?.memories) ? payload.memories : [];
    if (!items.length) {
      const empty = document.createElement("p");
      empty.className = "memory-empty";
      empty.textContent = payload?.enabled === false ? "Memory is turned off on this server." : "Nothing saved yet.";
      memoryList.append(empty);
    }
    items.forEach((item) => {
      const row = document.createElement("div");
      row.className = "memory-row";
      const text = document.createElement("span");
      text.className = "memory-text";
      text.textContent = item.content;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "icon-button memory-delete";
      remove.setAttribute("aria-label", `Forget: ${item.content}`);
      remove.title = "Forget this";
      remove.textContent = "×";
      remove.addEventListener("click", async () => {
        remove.disabled = true;
        try {
          const response = await apiFetch(`/api/v1/settings/memories/${encodeURIComponent(item.id)}`, { method: "DELETE" });
          const body = await response.json().catch(() => ({}));
          if (!response.ok) throw new Error(parseErrorPayload(body, response.status));
          renderMemories(body);
          setMemoryMessage("");
        } catch (error) {
          remove.disabled = false;
          setMemoryMessage(error instanceof Error ? error.message : "Could not delete that memory.", "error");
        }
      });
      row.append(text, remove);
      memoryList.append(row);
    });
    memoryClear.hidden = !items.length;
    memoryInput.disabled = payload?.enabled === false;
  }

  async function loadMemories() {
    setMemoryMessage("Loading…");
    try {
      const response = await apiFetch("/api/v1/settings/memories");
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(parseErrorPayload(payload, response.status));
      renderMemories(payload);
      setMemoryMessage("");
    } catch (error) {
      setMemoryMessage(error instanceof Error ? error.message : "Could not load your memories.", "error");
    }
  }

  document.querySelector("#open-memory")?.addEventListener("click", () => {
    if (appMenu) appMenu.open = false;
    if (!memoryDialog.open) memoryDialog.showModal();
    loadMemories();
  });
  document.querySelector("#memory-close")?.addEventListener("click", () => memoryDialog.close());
  memoryDialog?.addEventListener("click", (event) => { if (event.target === memoryDialog) memoryDialog.close(); });

  memoryForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const content = memoryInput.value.trim();
    if (content.length < 3) return;
    try {
      const response = await apiFetch("/api/v1/settings/memories", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(parseErrorPayload(body, response.status));
      memoryInput.value = "";
      renderMemories(body);
      setMemoryMessage("Saved. It applies from your next message.", "success");
    } catch (error) {
      setMemoryMessage(error instanceof Error ? error.message : "Could not save that memory.", "error");
    }
  });

  memoryClear?.addEventListener("click", async () => {
    if (!window.confirm("Delete everything the assistant remembers about you?")) return;
    try {
      const response = await apiFetch("/api/v1/settings/memories", { method: "DELETE" });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(parseErrorPayload(body, response.status));
      renderMemories(body);
      setMemoryMessage("All memories deleted.", "success");
    } catch (error) {
      setMemoryMessage(error instanceof Error ? error.message : "Could not delete your memories.", "error");
    }
  });

  document.querySelector("#open-api-keys")?.addEventListener("click", () => openKeysDialog());
  document.querySelector("#keys-close")?.addEventListener("click", () => keysDialog.close());
  keysDialog.addEventListener("click", (event) => { if (event.target === keysDialog) keysDialog.close(); });

  keysList.addEventListener("submit", async (event) => {
    event.preventDefault();
    const row = event.target.closest(".key-row");
    const input = row.querySelector("input");
    const apiKey = input.value.trim();
    if (!apiKey) { input.focus(); return; }
    const saveButton = row.querySelector(".key-save");
    saveButton.disabled = true;
    saveButton.textContent = "Checking…";
    setKeysMessage("");
    try {
      const response = await apiFetch(`/api/v1/settings/api-keys/${row.dataset.provider}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ api_key: apiKey }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(parseErrorPayload(payload, response.status));
      input.value = "";
      renderKeys(payload);
      setKeysMessage("Key saved.", "ok");
    } catch (error) {
      setKeysMessage(error instanceof Error ? error.message : "Could not save the key.", "error");
      saveButton.disabled = false;
      saveButton.textContent = "Save";
    }
  });

  keysList.addEventListener("click", async (event) => {
    const removeButton = event.target.closest(".key-remove");
    if (!removeButton) return;
    const row = removeButton.closest(".key-row");
    removeButton.disabled = true;
    try {
      const response = await apiFetch(`/api/v1/settings/api-keys/${row.dataset.provider}`, { method: "DELETE" });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(parseErrorPayload(payload, response.status));
      renderKeys(payload);
      setKeysMessage("Key removed.", "ok");
    } catch (error) {
      removeButton.disabled = false;
      setKeysMessage(error instanceof Error ? error.message : "Could not remove the key.", "error");
    }
  });



  // ── Approval banner (tools that can change data) ─────────────────────────────
  const approvalDock = document.querySelector("#approval-dock");

  function showApprovalInDock(event, status) {
    if (!approvalDock) return;
    const id = String(event.approval_id);
    let card = approvalDock.querySelector(`[data-approval="${CSS.escape(id)}"]`);
    if (status !== "started") {
      card?.remove();
      approvalDock.hidden = approvalDock.children.length === 0;
      return;
    }
    if (card) return;   // the server re-sends this event while waiting; build the card only once
    card = document.createElement("div");
    card.className = "approval-card";
    card.dataset.approval = id;
    const title = document.createElement("strong");
    title.textContent = String(event.title || "Approval needed");
    const detail = document.createElement("p");
    detail.textContent = String(event.detail || "");
    const bar = document.createElement("div");
    bar.className = "approval-bar";
    [["allow", "Allow once"], ["always", "Always allow"], ["deny", "Deny"]].forEach(([decision, label]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = decision === "deny" ? "approval-deny" : "approval-allow";
      button.textContent = label;
      button.addEventListener("click", async () => {
        bar.querySelectorAll("button").forEach((b) => { b.disabled = true; });
        try {
          const response = await apiFetch(`/api/v1/approvals/${id}`, {
            method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({ decision }),
          });
          if (!response.ok) throw new Error("This request is no longer waiting for an answer.");
          bar.textContent = decision === "deny" ? "Denied." : "Allowed.";
        } catch (error) {
          bar.textContent = error instanceof Error ? error.message : "Could not send your answer.";
        }
      });
      bar.append(button);
    });
    card.append(title, detail, bar);
    approvalDock.append(card);
    approvalDock.hidden = false;
    setTimeout(() => { card.remove(); approvalDock.hidden = approvalDock.children.length === 0; }, 130000);   // the server gives up after 120 s
    card.scrollIntoView({ block: "nearest" });
  }

  // ── MCP connectors ────────────────────────────────────────────────────────────
  const connectorsDialog = document.querySelector("#connectors-dialog");
  const connectorsList = document.querySelector("#connectors-list");
  const connectorsMessage = document.querySelector("#connectors-message");
  const connectorAddForm = document.querySelector("#connector-add");

  function setConnectorsMessage(text, kind = "info") {
    connectorsMessage.textContent = text || "";
    connectorsMessage.dataset.kind = kind;
    connectorsMessage.hidden = !text;
  }

  async function connectorsRequest(path, options = {}) {
    const response = await apiFetch(path, {
      ...options,
      headers: { Accept: "application/json", ...(options.body ? { "Content-Type": "application/json" } : {}) },
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(parseErrorPayload(payload, response.status));
    return payload;
  }

  function renderConnectors(items) {
    connectorsList.replaceChildren();
    if (!items.length) {
      const empty = document.createElement("p");
      empty.className = "keys-intro";
      empty.textContent = "No connectors yet.";
      connectorsList.append(empty);
      return;
    }
    items.forEach((item) => {
      const row = document.createElement("div");
      row.className = "key-row connector-row";
      row.dataset.id = item.id;
      const enabledTools = item.tools.filter((tool) => tool.enabled).length;
      const needsSignIn = item.auth_type === "oauth" && (!item.connected || item.needs_reauth);
      const status = item.enabled === false ? "Off · its tools are not used"
        : needsSignIn ? (item.connected ? "Sign in again" : "Not signed in")
        : item.last_error
        ? `Problem: ${item.last_error}`
        : `${item.tools.length} tool${item.tools.length === 1 ? "" : "s"} · ${enabledTools} enabled`;
      row.innerHTML = `
        <div class="key-row-head">
          <span class="key-name">${escapeHtml(item.name)}</span>
          <span class="key-badge">${item.auth_type === "oauth" ? "OAuth" : item.auth_type === "bearer" ? `Token ${escapeHtml(item.token_hint || "")}` : "No token"}</span>
          <span class="key-status" data-connected="${!item.last_error}">${escapeHtml(status)}</span>
        </div>
        <div class="connector-url">${escapeHtml(item.server_url)}</div>
        ${item.tools.length > 1 ? `<div class="connector-bulk" role="group" aria-label="Choose tools">
          <span>Tools:</span>
          <button type="button" class="connector-bulk-btn" data-mode="readonly" title="Turn on only the tools that cannot change data">Read-only</button>
          <button type="button" class="connector-bulk-btn" data-mode="all" title="Turn on every tool. Tools that change data still ask before each call.">All</button>
          <button type="button" class="connector-bulk-btn" data-mode="none">None</button>
        </div>` : ""}
        <div class="connector-tools">${item.tools.map((tool) => `
          <label class="connector-tool" title="${escapeHtml(tool.description)}">
            <input type="checkbox" data-tool="${escapeHtml(tool.name)}" data-readonly="${tool.read_only}" ${tool.enabled ? "checked" : ""}>
            <span>${escapeHtml(tool.name)}</span>
            <em data-readonly="${tool.read_only}">${tool.read_only ? "read-only" : "can change data"}</em>
          </label>`).join("")}</div>
        <div class="key-row-inputs">
          <label class="connector-enabled"><input type="checkbox" class="connector-toggle" ${item.enabled ? "checked" : ""}> On <small>(chat and research)</small></label>
          ${item.auth_type === "oauth" ? `<button type="button" class="key-save connector-signin">${item.connected && !item.needs_reauth ? "Reconnect" : "Connect"}</button>` : ""}
          <button type="button" class="key-save connector-test">Test</button>
          <button type="button" class="key-remove connector-remove">Remove</button>
        </div>`;
      row.classList.toggle("connector-off", item.enabled === false);
      connectorsList.append(row);
    });
  }

  async function loadConnectors() {
    setConnectorsMessage("");
    try {
      renderConnectors((await connectorsRequest("/api/v1/settings/connectors")).connectors);
    } catch (error) {
      setConnectorsMessage(error instanceof Error ? error.message : "Could not load connectors.", "error");
    }
  }

  document.querySelector("#open-connectors")?.addEventListener("click", () => {
    if (appMenu) appMenu.open = false;
    if (!connectorsDialog.open) connectorsDialog.showModal();
    loadConnectors();
    loadConnectorDirectory();
  });
  document.querySelector("#connectors-close")?.addEventListener("click", () => connectorsDialog.close());
  connectorsDialog?.addEventListener("click", (event) => { if (event.target === connectorsDialog) connectorsDialog.close(); });

  async function refreshConnectorRow(row, request, okText) {
    setConnectorsMessage("");
    row.querySelectorAll("button, input").forEach((el) => { el.disabled = true; });
    try {
      await request();
      await loadConnectors();
      if (okText) setConnectorsMessage(okText, "ok");
    } catch (error) {
      setConnectorsMessage(error instanceof Error ? error.message : "That did not work.", "error");
      row.querySelectorAll("button, input").forEach((el) => { el.disabled = false; });
    }
  }

  connectorAddForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(connectorAddForm);
    const name = String(data.get("name") || "").trim();
    const serverUrl = String(data.get("server_url") || "").trim();
    if (!name || !serverUrl) { setConnectorsMessage("Enter a name and the server URL.", "error"); return; }
    const button = connectorAddForm.querySelector("button");
    button.disabled = true;
    button.textContent = "Testing…";
    try {
      const authType = String(data.get("auth_type") || "none");
      const token = String(data.get("token") || "").trim();
      if (authType === "bearer" && !token) throw new Error("Enter the access token, or choose another sign-in type.");
      const created = await connectorsRequest("/api/v1/settings/connectors", {
        method: "POST", body: JSON.stringify({
          name, server_url: serverUrl, auth_type: authType, token: authType === "bearer" ? token : null,
          oauth_client_id: authType === "oauth" ? String(data.get("oauth_client_id") || "").trim() || null : null,
          oauth_client_secret: authType === "oauth" ? String(data.get("oauth_client_secret") || "").trim() || null : null,
        }),
      });
      connectorAddForm.reset();
      syncAuthFields();
      await loadConnectors();
      if (authType === "oauth") {
        setConnectorsMessage("Saved. Opening the sign-in page…", "ok");
        await startConnectorSignIn(created.id);
        return;
      }
      setConnectorsMessage(created.last_error ? `Saved, but the test failed: ${created.last_error}` : `Connected. ${created.tools.length} tools found.`,
        created.last_error ? "error" : "ok");
    } catch (error) {
      setConnectorsMessage(error instanceof Error ? error.message : "Could not add the connector.", "error");
    } finally {
      button.disabled = false;
      button.textContent = "Add and test";
    }
  });

  async function loadConnectorDirectory() {
    const select = document.querySelector("#connector-directory");
    try {
      const data = await connectorsRequest("/api/v1/connector-directory");
      select.replaceChildren(new Option(data.directory_only ? "Choose a connector…" : "Quick add from the list…", ""));
      data.entries.forEach((entry) => {
        const option = new Option(entry.description ? `${entry.name} — ${entry.description}` : entry.name, entry.id);
        option.dataset.url = entry.server_url;
        option.dataset.auth = entry.auth_type;
        option.dataset.name = entry.name;
        select.append(option);
      });
      select.hidden = data.entries.length === 0;
      if (data.directory_only) connectorAddForm.elements.server_url.readOnly = true;
    } catch { select.hidden = true; }
  }
  document.querySelector("#connector-directory")?.addEventListener("change", (event) => {
    const option = event.target.selectedOptions[0];
    if (!option || !option.dataset.url) return;
    connectorAddForm.elements.name.value = option.dataset.name;
    connectorAddForm.elements.server_url.value = option.dataset.url;
    connectorAddForm.elements.auth_type.value = option.dataset.auth;
    syncAuthFields();
  });

  function syncAuthFields() {
    const kind = connectorAddForm.elements.auth_type.value;
    connectorAddForm.elements.token.hidden = kind !== "bearer";
    connectorAddForm.elements.oauth_client_id.hidden = kind !== "oauth";
    connectorAddForm.elements.oauth_client_secret.hidden = kind !== "oauth";
  }
  connectorAddForm?.elements.auth_type.addEventListener("change", syncAuthFields);

  async function startConnectorSignIn(id) {
    try {
      const started = await connectorsRequest(`/api/v1/settings/connectors/${id}/oauth/start`, { method: "POST" });
      const target = new URL(started.authorization_url);
      if (target.protocol !== "https:" && !["localhost", "127.0.0.1"].includes(target.hostname)) throw new Error("The sign-in address is not safe.");
      window.location.assign(target.toString());   // the server redirects back to /ui when the sign-in is done
    } catch (error) {
      setConnectorsMessage(error instanceof Error ? error.message : "Could not start the sign-in.", "error");
    }
  }

  connectorsList?.addEventListener("click", (event) => {
    const row = event.target.closest(".connector-row");
    if (!row) return;
    const id = row.dataset.id;
    if (event.target.closest(".connector-signin")) {
      event.target.closest(".connector-signin").disabled = true;
      startConnectorSignIn(id);
    } else if (event.target.closest(".connector-test")) {
      refreshConnectorRow(row, () => connectorsRequest(`/api/v1/settings/connectors/${id}/test`, { method: "POST" }), "Tested.");
    } else if (event.target.closest(".connector-bulk-btn")) {
      // Turn many tools on or off at once. Tools that change data still ask before every call.
      const mode = event.target.closest(".connector-bulk-btn").dataset.mode;
      const overrides = {};
      row.querySelectorAll("[data-tool]").forEach((box) => {
        overrides[box.dataset.tool] = mode === "all" ? true : mode === "none" ? false : box.dataset.readonly === "true";
      });
      refreshConnectorRow(row, () => connectorsRequest(`/api/v1/settings/connectors/${id}`, {
        method: "PATCH", body: JSON.stringify({ tool_overrides: overrides }),
      }), "");
    } else if (event.target.closest(".connector-remove")) {
      refreshConnectorRow(row, () => connectorsRequest(`/api/v1/settings/connectors/${id}`, { method: "DELETE" }), "Connector removed.");
    }
  });

  connectorsList?.addEventListener("change", (event) => {
    const row = event.target.closest(".connector-row");
    if (!row) return;
    const id = row.dataset.id;
    if (event.target.matches(".connector-toggle")) {
      refreshConnectorRow(row, () => connectorsRequest(`/api/v1/settings/connectors/${id}`, {
        method: "PATCH", body: JSON.stringify({ enabled: event.target.checked }),
      }), "");
    } else if (event.target.matches("[data-tool]")) {
      const overrides = {};
      row.querySelectorAll("[data-tool]").forEach((box) => { overrides[box.dataset.tool] = box.checked; });
      refreshConnectorRow(row, () => connectorsRequest(`/api/v1/settings/connectors/${id}`, {
        method: "PATCH", body: JSON.stringify({ tool_overrides: overrides }),
      }), "");
    }
  });

  // Back from the OAuth sign-in page: reopen the Connectors dialog with the result, then clean the address bar.
  function showConnectorReturn() {
    const params = new URLSearchParams(window.location.search);
    const outcome = params.get("connector");
    if (!outcome) return;
    history.replaceState(null, "", window.location.pathname);
    connectorsDialog.showModal();
    loadConnectors().then(() => setConnectorsMessage(
      outcome === "ok" ? "Signed in. Press Test to load the tools." : (params.get("message") || "The sign-in failed."),
      outcome === "ok" ? "ok" : "error"));
  }

  function showSessionRestoreFailure(message, retryAfterSeconds = 0) {
    if (sessionRestoreRetryTimer) {
      window.clearInterval(sessionRestoreRetryTimer);
      sessionRestoreRetryTimer = null;
    }
    if (sessionRestoreScreen) sessionRestoreScreen.hidden = false;
    authScreen.hidden = true;
    appShell.hidden = true;
    if (sessionRestoreTitle) sessionRestoreTitle.textContent = "Your session hasn't been cleared";
    if (sessionRestoreCopy) sessionRestoreCopy.textContent = message;
    if (sessionRestoreSpinner) sessionRestoreSpinner.hidden = true;
    if (!sessionRestoreRetry) return;
    sessionRestoreRetry.hidden = false;

    let remaining = Math.max(0, Math.ceil(retryAfterSeconds));
    const updateRetryButton = () => {
      sessionRestoreRetry.disabled = remaining > 0;
      sessionRestoreRetry.textContent = remaining > 0 ? `Try again in ${remaining}s` : "Try again";
    };
    updateRetryButton();
    if (remaining > 0) {
      sessionRestoreRetryTimer = window.setInterval(() => {
        remaining = Math.max(0, remaining - 1);
        updateRetryButton();
        if (remaining === 0 && sessionRestoreRetryTimer) {
          window.clearInterval(sessionRestoreRetryTimer);
          sessionRestoreRetryTimer = null;
        }
      }, 1000);
    }
  }

  async function restoreWorkspaceSession() {
    if (sessionRestoreScreen) sessionRestoreScreen.hidden = false;
    authScreen.hidden = true;
    appShell.hidden = true;
    if (sessionRestoreTitle) sessionRestoreTitle.textContent = "Restoring your workspace";
    if (sessionRestoreCopy) sessionRestoreCopy.textContent = "Checking your secure session…";
    if (sessionRestoreSpinner) sessionRestoreSpinner.hidden = false;
    if (sessionRestoreRetry) {
      sessionRestoreRetry.hidden = true;
      sessionRestoreRetry.disabled = true;
    }
    if (sessionRestoreRetryTimer) {
      window.clearInterval(sessionRestoreRetryTimer);
      sessionRestoreRetryTimer = null;
    }

    const restored = await refreshAccessToken();
    if (restored === false) {
      const hadSession = Boolean(localStorage.getItem(accountEmailStorageKey));
      const message = hadSession
        ? "Your session has expired. Please sign in again. Your saved conversations and files are safe."
        : "";
      showAuthScreen(message);
      return;
    }
    if (restored === null) {
      const message = lastRefreshFailure === "rate-limited"
        ? `Too many session checks were made in a short time. Your login is not being treated as expired. Please retry in ${lastRefreshRetryAfterSeconds || 5} seconds.`
        : lastRefreshFailure === "network"
          ? "We couldn't reach the session service. Check that Research Agent is running and try again."
          : "The session service is temporarily unavailable. Your sign-in has not been cleared. Please try again shortly.";
      showSessionRestoreFailure(message, lastRefreshRetryAfterSeconds);
      return;
    }

    const email = localStorage.getItem(accountEmailStorageKey) || "";
    showAuthenticatedWorkspace(email);
    await refreshConversations();
    if (accessToken && currentConversationId) await loadConversation(currentConversationId);
    else showEmptyState();
    showConnectorReturn();
  }

  sessionRestoreRetry?.addEventListener("click", () => { void restoreWorkspaceSession(); });

  async function initialize() {
    // Keep the login form hidden until the refresh-cookie check finishes, preventing a login-page flash on reload.
    if (sessionRestoreScreen) sessionRestoreScreen.hidden = false;
    authScreen.hidden = true;
    appShell.hidden = true;
    applyTheme(localStorage.getItem(themeStorageKey) || "system", false);
    const savedSidebar = localStorage.getItem(sidebarStorageKey);
    setSidebarCollapsed(savedSidebar === null ? window.matchMedia("(max-width: 760px)").matches : savedSidebar === "true", false);

    // Remove access tokens stored by an older build; they are no longer kept in browser storage.
    const legacyEmail = sessionStorage.getItem("researchAgent.accountEmail");
    if (legacyEmail && !localStorage.getItem(lastAccountEmailStorageKey)) {
      localStorage.setItem(lastAccountEmailStorageKey, legacyEmail);
    }
    sessionStorage.removeItem(legacyAccessTokenStorageKey);
    sessionStorage.removeItem("researchAgent.accountEmail");

    await restoreWorkspaceSession();
  }

  // The small, explicit surface workspace.js may use; nothing else of this file is exposed.
  window.AppBridge = Object.freeze({
    apiFetch,
    showToast,
    showError,
    confirmFileRemoval,
    conversationId: () => currentConversationId,
    loadConversation: (conversationId) => loadConversation(conversationId),
    startNewChat: () => startNewChat(),
    refreshConversations: () => refreshConversations(),
    isStreaming: () => isStreaming,
    setWorkspaceCount(count) {
      workspaceFileCount = Math.max(0, Number(count) || 0);
      renderFiles(lastExportFiles);
    },
  });

  initialize();
})();
