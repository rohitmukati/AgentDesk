// Files the agent made in this chat's workspace: a list in the content panel, a preview dialog and download / delete.
//
// Security: file names and contents come from a model and are untrusted. Everything is written with textContent (never
// innerHTML), and an HTML file is previewed only inside <iframe sandbox="allow-scripts" srcdoc=...> WITHOUT
// allow-same-origin, so its scripts run in an opaque origin and cannot read this app's tokens or call its API.
(() => {
  "use strict";

  const section = document.querySelector("#ws-section");
  const list = document.querySelector("#ws-list");
  const total = document.querySelector("#ws-total");
  const dialog = document.querySelector("#ws-dialog");
  if (!section || !list || !dialog) return;

  const dialogTitle = document.querySelector("#ws-dialog-title");
  const dialogMeta = document.querySelector("#ws-dialog-meta");
  const dialogBody = document.querySelector("#ws-dialog-body");
  const dialogTabs = document.querySelector("#ws-dialog-tabs");
  const tabPreview = document.querySelector("#ws-tab-preview");
  const tabCode = document.querySelector("#ws-tab-code");
  const dialogNote = document.querySelector("#ws-dialog-note");
  const dialogDownload = document.querySelector("#ws-dialog-download");
  const dialogDelete = document.querySelector("#ws-dialog-delete");
  const dialogClose = document.querySelector("#ws-dialog-close");
  const dialogHint = dialog.querySelector(".artifact-preview-hint");

  const IMAGE_TYPES = { png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif", webp: "image/webp" };
  let activeFile = null;
  let activeSource = null;      // where the open file comes from: this chat's workspace (default) or a project
  let activeConversation = null;
  let blobUrls = [];

  const bridge = () => window.AppBridge;
  const extension = (path) => (path.includes(".") ? path.split(".").pop().toLowerCase() : "");
  const baseName = (path) => path.split("/").pop() || path;
  const kindOf = (path) => {
    const ext = extension(path);
    if (ext === "html" || ext === "htm") return "html";
    if (ext === "svg") return "svg";
    if (ext in IMAGE_TYPES) return "image";
    return "text";
  };
  const formatSize = (bytes) => (bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1048576).toFixed(1)} MB`);
  const url = (conversationId, suffix = "", path = "") =>
    `/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace${suffix}${path ? `?path=${encodeURIComponent(path)}` : ""}`;

  async function errorText(response, fallback) {
    const payload = await response.json().catch(() => ({}));
    return typeof payload.detail === "string" ? payload.detail : fallback;
  }

  // ── list ───────────────────────────────────────────────────────────────────
  function render(files) {
    list.replaceChildren();
    files.forEach((file) => list.append(row(file)));
    section.hidden = files.length === 0;
    if (total) total.textContent = String(files.length);
    bridge()?.setWorkspaceCount(files.length);
  }

  function row(file) {
    const name = baseName(file.path);
    const item = document.createElement("div");
    item.className = "file-row";

    const open = document.createElement("button");
    open.type = "button";
    open.className = "file-open";
    open.title = `Open ${file.path}`;
    const badge = document.createElement("span");
    badge.className = "file-badge";
    badge.dataset.kind = kindOf(file.path);
    badge.textContent = (extension(file.path) || "file").slice(0, 4).toUpperCase();
    const main = document.createElement("span");
    main.className = "file-main";
    const label = document.createElement("span");
    label.className = "file-name";
    label.textContent = file.path;
    const meta = document.createElement("span");
    meta.className = "file-time";
    meta.textContent = formatSize(file.size);
    main.append(label, meta);
    open.append(badge, main);
    open.addEventListener("click", () => openFile(file));

    const actions = document.createElement("div");
    actions.className = "file-row-actions";
    const download = document.createElement("button");
    download.type = "button";
    download.className = "file-download";
    download.title = "Download file";
    download.setAttribute("aria-label", `Download ${name}`);
    download.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5v11M7.5 10.5 12 15l4.5-4.5M5 19.5h14"></path></svg>';
    download.addEventListener("click", async () => {
      download.disabled = true;
      try { await downloadFile(file, null); } finally { download.disabled = false; }
    });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "file-delete";
    remove.title = "Delete file";
    remove.setAttribute("aria-label", `Delete ${name}`);
    remove.textContent = "×";
    remove.addEventListener("click", () => removeFile(file, remove));
    actions.append(download, remove);

    item.append(open, actions);
    return item;
  }

  async function refresh(conversationId) {
    activeConversation = conversationId || null;
    if (!activeConversation || !bridge()) { render([]); return; }
    try {
      const response = await bridge().apiFetch(url(activeConversation));
      if (!response.ok) { if (bridge().conversationId() === conversationId) render([]); return; }
      const files = await response.json().catch(() => []);
      if (bridge().conversationId() === conversationId) render(Array.isArray(files) ? files : []);
    } catch {
      if (bridge().conversationId() === conversationId) render([]);
    }
  }

  // ── download / delete ──────────────────────────────────────────────────────
  async function downloadFile(file, downloadUrl) {
    try {
      const response = await bridge().apiFetch(downloadUrl || url(bridge().conversationId(), "/download", file.path));
      if (!response.ok) { bridge().showError(await errorText(response, "Could not download this file.")); return; }
      const blob = await response.blob();
      const link = document.createElement("a");
      const href = URL.createObjectURL(blob);
      link.href = href;
      link.download = baseName(file.path);
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(href), 4000);
    } catch (error) {
      bridge().showError(error instanceof Error ? error.message : "Could not download this file.");
    }
  }

  async function removeFile(file, button) {
    const confirmed = await bridge().confirmFileRemoval(baseName(file.path));
    if (!confirmed) return;
    const conversationId = bridge().conversationId();
    button.disabled = true;
    try {
      const response = await bridge().apiFetch(url(conversationId, "", file.path), { method: "DELETE" });
      if (response.ok || response.status === 404) {
        if (dialog.open && activeFile && activeFile.path === file.path) closeDialog();
        await refresh(conversationId);
        bridge().showToast(`“${baseName(file.path)}” was deleted.`, "success");
      } else {
        bridge().showError(await errorText(response, "Could not delete this file."));
      }
    } catch (error) {
      bridge().showError(error instanceof Error ? error.message : "Could not delete this file.");
    } finally {
      button.disabled = false;
    }
  }

  // ── preview dialog ─────────────────────────────────────────────────────────
  function clearBody() {
    dialogBody.replaceChildren();          // removing the iframe also stops any script running inside it
    blobUrls.forEach((href) => URL.revokeObjectURL(href));
    blobUrls = [];
  }

  function closeDialog() {
    if (dialog.open) dialog.close();
    clearBody();
    activeFile = null;
    activeSource = null;
  }

  function showCode(text) {
    clearBody();
    const pre = document.createElement("pre");
    pre.className = "ws-code";
    const code = document.createElement("code");
    code.textContent = text;
    pre.append(code);
    dialogBody.append(pre);
  }

  function showFrame(html) {
    clearBody();
    const frame = document.createElement("iframe");
    frame.className = "ws-frame";
    frame.title = "Preview of the generated page";
    frame.setAttribute("sandbox", "allow-scripts");      // no allow-same-origin: the page cannot reach this app
    frame.setAttribute("referrerpolicy", "no-referrer");
    frame.srcdoc = html;
    dialogBody.append(frame);
  }

  function showImage(blob, alt) {
    clearBody();
    const href = URL.createObjectURL(blob);
    blobUrls.push(href);
    const img = document.createElement("img");
    img.className = "ws-image";
    img.alt = alt;
    img.src = href;
    dialogBody.append(img);
  }

  function setTab(tab) {
    tabPreview.setAttribute("aria-pressed", String(tab === "preview"));
    tabCode.setAttribute("aria-pressed", String(tab === "code"));
  }

  function chatSource(file) {
    const conversationId = bridge().conversationId();
    return { contentUrl: url(conversationId, "/content", file.path), downloadUrl: url(conversationId, "/download", file.path),
             canDelete: true, hint: "Saved in this chat's workspace" };
  }

  // A project's file, opened read-only (it is removed in the Projects dialog, where it is managed).
  function openProjectFile(projectId, file) {
    const base = `/api/v1/projects/${encodeURIComponent(projectId)}/files`;
    const query = `?path=${encodeURIComponent(file.path)}`;
    return openSource(file, { contentUrl: `${base}/content${query}`, downloadUrl: `${base}/download${query}`,
                              canDelete: false, hint: "Shared project file" });
  }

  const openFile = (file) => openSource(file, chatSource(file));

  async function openSource(file, source) {
    activeFile = file;
    activeSource = source;
    dialogDelete.hidden = !source.canDelete;
    if (dialogHint) dialogHint.textContent = source.hint;
    dialogTitle.textContent = baseName(file.path);
    dialogMeta.textContent = `${file.path} · ${formatSize(file.size)}`;
    dialogNote.hidden = true;
    dialogTabs.hidden = true;
    clearBody();
    dialogBody.textContent = "Loading…";
    if (!dialog.open) dialog.showModal();
    try {
      const kind = kindOf(file.path);
      if (kind === "image") {
        const response = await bridge().apiFetch(source.downloadUrl);
        if (!response.ok) throw new Error(await errorText(response, "Could not open this file."));
        const blob = await response.blob();
        showImage(new Blob([blob], { type: IMAGE_TYPES[extension(file.path)] }), baseName(file.path));
        return;
      }
      const response = await bridge().apiFetch(source.contentUrl);
      if (!response.ok) throw new Error(await errorText(response, "Could not open this file."));
      const data = await response.json();
      if (!data.is_text) {
        clearBody();
        dialogBody.textContent = "This file has no preview. Use Download to open it.";
        return;
      }
      if (data.truncated) {
        dialogNote.textContent = "Only the first part of this long file is shown. Download it to see everything.";
        dialogNote.hidden = false;
      }
      if (kind === "html" || kind === "svg") {
        dialogTabs.hidden = false;
        const preview = () => {
          setTab("preview");
          if (kind === "html") showFrame(data.content);
          else showImage(new Blob([data.content], { type: "image/svg+xml" }), baseName(file.path));   // an <img> never runs SVG scripts
        };
        tabPreview.onclick = preview;
        tabCode.onclick = () => { setTab("code"); showCode(data.content); };
        preview();
      } else {
        showCode(data.content);
      }
    } catch (error) {
      clearBody();
      dialogBody.textContent = error instanceof Error ? error.message : "Could not open this file.";
    }
  }

  dialogClose?.addEventListener("click", closeDialog);
  dialog.addEventListener("close", () => { clearBody(); activeFile = null; activeSource = null; });
  dialog.addEventListener("click", (event) => { if (event.target === dialog) closeDialog(); });
  dialogDownload?.addEventListener("click", async () => {
    if (!activeFile) return;
    dialogDownload.disabled = true;
    try { await downloadFile(activeFile, activeSource && activeSource.downloadUrl); } finally { dialogDownload.disabled = false; }
  });
  dialogDelete?.addEventListener("click", () => { if (activeFile && activeSource && activeSource.canDelete) removeFile(activeFile, dialogDelete); });

  window.WorkspaceFiles = Object.freeze({ refresh, openProjectFile });
})();
