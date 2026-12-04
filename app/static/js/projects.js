// Projects: groups of chats that share instructions and files.
//
//   * the folder button in the sidebar opens the Projects dialog (list, create, edit, files, chats, delete)
//   * the menu at the top of a chat shows the project of the open chat and moves the chat into or out of a project
//
// The server (app/api/project_routes.py) is the authority on every rule; the limits below only give early, friendly
// messages. Names, instructions and file names are untrusted text and are only ever written with textContent.
(() => {
  "use strict";

  const $ = (selector) => document.querySelector(selector);
  const dialog = $("#projects-dialog");
  const select = $("#chat-project-select");
  const openButton = $("#projects-button");
  if (!dialog || !select || !openButton) return;

  const listView = $("#projects-list-view");
  const detailView = $("#project-detail-view");
  const listBox = $("#projects-list");
  const createForm = $("#project-create-form");
  const createName = $("#project-create-name");
  const nameInput = $("#project-name");
  const instructionsInput = $("#project-instructions");
  const countLabel = $("#project-instructions-count");
  const saveButton = $("#project-save");
  const filesBox = $("#project-files");
  const filesTotal = $("#project-files-total");
  const fileInput = $("#project-file-input");
  const addFileButton = $("#project-add-file");
  const chatsBox = $("#project-chats");
  const chatsTotal = $("#project-chats-total");
  const newChatButton = $("#project-new-chat");
  const deleteButton = $("#project-delete");
  const message = $("#projects-message");

  const bridge = () => window.AppBridge;
  const MAX_BYTES = { image: 5_000_000, pdf: 10_000_000, text: 300_000 };
  const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];
  const TEXT_EXT = new Set(["txt", "md", "markdown", "csv", "tsv", "json", "jsonl", "yaml", "yml", "xml", "html", "css", "js", "ts",
    "tsx", "jsx", "py", "java", "c", "h", "cpp", "go", "rs", "rb", "php", "sh", "sql", "toml", "ini", "log", "cfg", "env"]);
  const TEXT_MIME = ["application/json", "application/xml", "application/x-yaml", "application/yaml"];

  let projects = [];          // the signed-in user's projects (reloaded every time, never kept across accounts)
  let open = null;            // the project shown in the detail view
  let openChatId = null;      // the chat that is open in the main window
  let selectToken = 0;        // guards against a slow answer arriving after the user switched chats

  // ── small helpers ────────────────────────────────────────────────────────────────────────────────────────────
  const size = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`);
  const ext = (name) => (name.includes(".") ? name.split(".").pop().toLowerCase() : "");

  function errorText(body, status) {
    const detail = body && body.detail;
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail) && detail.length) return detail.map((item) => item && item.msg).filter(Boolean).join(" ") || "Please check what you typed.";
    return `Something went wrong (${status}).`;
  }

  async function request(url, options = {}) {
    const headers = { Accept: "application/json", ...(options.body ? { "Content-Type": "application/json" } : {}) };
    const response = await bridge().apiFetch(url, { ...options, headers });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(errorText(body, response.status));
    return body;
  }

  function say(text, kind = "info") {
    message.hidden = !text;
    message.textContent = text || "";
    message.dataset.kind = kind;
  }

  const fail = (error, fallback) => say(error instanceof Error ? error.message : fallback, "error");

  function row(label, note, onOpen, removeLabel, onRemove) {
    const item = document.createElement("div");
    item.className = "memory-row";
    const main = document.createElement(onOpen ? "button" : "span");
    main.className = onOpen ? "project-row-main" : "memory-text";
    if (onOpen) { main.type = "button"; main.addEventListener("click", onOpen); }
    main.textContent = label;
    item.append(main);
    if (note) {
      const small = document.createElement("span");
      small.className = "project-row-note";
      small.textContent = note;
      item.append(small);
    }
    if (onRemove) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "icon-button memory-delete";
      remove.setAttribute("aria-label", removeLabel);
      remove.title = removeLabel;
      remove.textContent = "×";
      remove.addEventListener("click", async () => {
        remove.disabled = true;
        try { await onRemove(); } finally { remove.disabled = false; }
      });
      item.append(remove);
    }
    return item;
  }

  function empty(text) {
    const p = document.createElement("p");
    p.className = "memory-empty";
    p.textContent = text;
    return p;
  }

  // ── the project list ─────────────────────────────────────────────────────────────────────────────────────────
  async function loadProjects() {
    projects = await request("/api/v1/projects");
    return projects;
  }

  function renderList() {
    listBox.replaceChildren();
    if (!projects.length) listBox.append(empty("No projects yet. Create one below."));
    projects.forEach((project) => {
      listBox.append(row(project.name, "", () => showProject(project.project_id), `Delete project ${project.name}`, () => removeProject(project)));
    });
  }

  function showList() {
    open = null;
    listView.hidden = false;
    detailView.hidden = true;
    say("");
    renderList();
  }

  async function openDialog() {
    const menu = $("#app-menu");
    if (menu) menu.open = false;
    if (!dialog.open) dialog.showModal();
    showList();
    say("Loading…");
    try {
      await loadProjects();
      say("");
      renderList();
    } catch (error) { fail(error, "Could not load your projects."); }
  }

  createForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = createName.value.trim();
    if (!name) return;
    try {
      const project = await request("/api/v1/projects", { method: "POST", body: JSON.stringify({ name, instructions: "" }) });
      createName.value = "";
      await loadProjects();
      fillSelect();
      await showProject(project.project_id);
    } catch (error) { fail(error, "Could not create the project."); }
  });

  async function removeProject(project) {
    if (!window.confirm(`Delete the project "${project.name}" and its files? Its chats are kept as ordinary chats.`)) return;
    try {
      await request(`/api/v1/projects/${encodeURIComponent(project.project_id)}`, { method: "DELETE" });
      await loadProjects();
      showList();
      fillSelect();
      await refreshSelectedValue();
      tagChats();
    } catch (error) { fail(error, "Could not delete the project."); }
  }

  // ── one project ──────────────────────────────────────────────────────────────────────────────────────────────
  function updateCount() {
    countLabel.textContent = `${instructionsInput.value.length} / 8000`;
  }
  instructionsInput.addEventListener("input", updateCount);

  async function showProject(projectId) {
    say("Loading…");
    try {
      open = await request(`/api/v1/projects/${encodeURIComponent(projectId)}`);
      listView.hidden = true;
      detailView.hidden = false;
      nameInput.value = open.name;
      instructionsInput.value = open.instructions || "";
      updateCount();
      await Promise.all([renderFiles(), renderChats()]);
      say("");
    } catch (error) { fail(error, "Could not open the project."); }
  }

  $("#project-back").addEventListener("click", async () => {
    showList();
    try { await loadProjects(); renderList(); } catch (error) { fail(error, "Could not load your projects."); }
  });

  saveButton.addEventListener("click", async () => {
    if (!open) return;
    saveButton.disabled = true;
    try {
      open = await request(`/api/v1/projects/${encodeURIComponent(open.project_id)}`, {
        method: "PATCH", body: JSON.stringify({ name: nameInput.value.trim() || open.name, instructions: instructionsInput.value }) });
      nameInput.value = open.name;
      say("Saved. New messages in this project's chats will use it.", "ok");
      await loadProjects();
      fillSelect();
      await refreshSelectedValue();
      tagChats();
    } catch (error) { fail(error, "Could not save the project."); }
    finally { saveButton.disabled = false; }
  });

  deleteButton.addEventListener("click", () => { if (open) removeProject(open); });

  // files
  async function renderFiles() {
    const projectId = open.project_id;
    const files = await request(`/api/v1/projects/${encodeURIComponent(projectId)}/files`);
    filesBox.replaceChildren();
    filesTotal.textContent = String(files.length);
    if (!files.length) filesBox.append(empty("No files yet. Add notes, PDFs, images or text files."));
    files.forEach((file) => {
      filesBox.append(row(file.path, size(file.size), () => window.WorkspaceFiles?.openProjectFile(projectId, file), `Remove ${file.path}`, async () => {
        try {
          await request(`/api/v1/projects/${encodeURIComponent(open.project_id)}/files?path=${encodeURIComponent(file.path)}`, { method: "DELETE" });
          await renderFiles();
          say("");
        } catch (error) { fail(error, "Could not remove the file."); }
      }));
    });
  }

  function kindOf(file) {
    const mime = (file.type || "").toLowerCase();
    if (IMAGE_TYPES.includes(mime)) return "image";
    if (mime === "application/pdf" || ext(file.name) === "pdf") return "pdf";
    if (mime.startsWith("text/") || TEXT_MIME.includes(mime)) return "text";
    if ((mime === "" || mime === "application/octet-stream") && TEXT_EXT.has(ext(file.name))) return "text";
    return null;
  }

  function toBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error("Could not read the file."));
      reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
      reader.readAsDataURL(file);
    });
  }

  async function uploadFiles(fileList) {
    if (!open) return;
    const projectId = open.project_id;
    const problems = [];
    let added = 0;
    addFileButton.disabled = true;
    try {
      for (const file of Array.from(fileList || [])) {
        const kind = kindOf(file);
        if (!kind) { problems.push(`“${file.name}” is not supported (images, PDFs and text files only).`); continue; }
        if (file.size === 0) { problems.push(`“${file.name}” is empty.`); continue; }
        if (file.size > MAX_BYTES[kind]) { problems.push(`“${file.name}” is too large (limit ${size(MAX_BYTES[kind])}).`); continue; }
        try {
          const data = await toBase64(file);
          const mime = kind === "pdf" ? "application/pdf" : (file.type || "text/plain");
          await request(`/api/v1/projects/${encodeURIComponent(projectId)}/files`, { method: "POST", body: JSON.stringify({ name: file.name, mime_type: mime, data }) });
          added += 1;
        } catch (error) { problems.push(`“${file.name}”: ${error instanceof Error ? error.message : "upload failed."}`); }
      }
    } finally { addFileButton.disabled = false; fileInput.value = ""; }
    if (open && open.project_id === projectId) await renderFiles().catch(() => {});
    if (problems.length) say(problems.join(" "), "error");
    else if (added) say(added === 1 ? "File added." : `${added} files added.`, "ok");
  }

  addFileButton.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => uploadFiles(fileInput.files));

  // chats
  async function renderChats() {
    const chats = await request(`/api/v1/projects/${encodeURIComponent(open.project_id)}/conversations`);
    chatsBox.replaceChildren();
    chatsTotal.textContent = String(chats.length);
    if (!chats.length) chatsBox.append(empty("No chats yet."));
    chats.forEach((chat) => {
      chatsBox.append(row(chat.title || "New conversation", "", () => { dialog.close(); bridge().loadConversation(chat.conversation_id); }));
    });
  }

  newChatButton.addEventListener("click", async () => {
    if (!open) return;
    if (bridge().isStreaming()) { say("Wait for the current answer to finish first.", "error"); return; }
    newChatButton.disabled = true;
    try {
      const chat = await request(`/api/v1/projects/${encodeURIComponent(open.project_id)}/conversations`, { method: "POST" });
      dialog.close();
      await bridge().loadConversation(chat.conversation_id);
      await bridge().refreshConversations();
    } catch (error) { fail(error, "Could not start a chat in this project."); }
    finally { newChatButton.disabled = false; }
  });

  // ── the menu at the top of a chat ────────────────────────────────────────────────────────────────────────────
  function fillSelect() {
    const keep = select.value;
    select.replaceChildren();
    const none = document.createElement("option");
    none.value = "";
    none.textContent = "No project";
    select.append(none);
    projects.forEach((project) => {
      const option = document.createElement("option");
      option.value = project.project_id;
      option.textContent = `Project: ${project.name}`;
      select.append(option);
    });
    select.value = [...select.options].some((o) => o.value === keep) ? keep : "";
  }

  async function refreshSelectedValue() {
    if (!openChatId) return;
    const chatId = openChatId;
    try {
      const info = await request(`/api/v1/conversations/${encodeURIComponent(chatId)}/project`);
      if (chatId !== openChatId) return;
      select.value = [...select.options].some((o) => o.value === (info.project_id || "")) ? (info.project_id || "") : "";
    } catch { /* leave the menu as it is */ }
  }

  async function onConversationChanged(chatId) {
    openChatId = chatId || null;
    const token = ++selectToken;
    if (!chatId) { select.hidden = true; return; }
    try {
      const [list, info] = await Promise.all([request("/api/v1/projects"), request(`/api/v1/conversations/${encodeURIComponent(chatId)}/project`)]);
      if (token !== selectToken) return;
      projects = list;
      fillSelect();
      select.value = [...select.options].some((o) => o.value === (info.project_id || "")) ? (info.project_id || "") : "";
      select.hidden = false;
    } catch {
      if (token === selectToken) select.hidden = true;     // projects are not available (for example the migration has not been run): hide the menu
    }
  }

  select.addEventListener("change", async () => {
    const chatId = openChatId;
    if (!chatId) return;
    const wanted = select.value || null;
    select.disabled = true;
    try {
      await request(`/api/v1/conversations/${encodeURIComponent(chatId)}/project`, { method: "PUT", body: JSON.stringify({ project_id: wanted }) });
      const target = projects.find((p) => p.project_id === wanted);
      bridge().showToast(target ? `This chat is now in the project “${target.name}”.` : "This chat is no longer in a project.", "success");
      tagChats();
    } catch (error) {
      bridge().showToast(error instanceof Error ? error.message : "Could not move the chat.", "error");
      await refreshSelectedValue();
    } finally { select.disabled = false; }
  });

  // ── the project tag in the sidebar chat list ─────────────────────────────────────────────────────────────────
  // Adds a small label with the project name to every chat row that belongs to a project. One extra request; if it fails
  // (for example the migration has not been run) the list stays exactly as it was.
  let tagToken = 0;
  async function tagChats() {
    const token = ++tagToken;
    const rows = document.querySelectorAll("#history-list .history-row");
    if (!rows.length) return;
    let chats = {};
    try { chats = (await request("/api/v1/project-chats")).chats || {}; } catch { return; }
    if (token !== tagToken) return;
    document.querySelectorAll("#history-list .history-row").forEach((row) => {
      row.querySelector(".history-project")?.remove();
      const info = chats[row.dataset.conversationId];
      const anchor = row.querySelector(".history-select");
      if (!info || !anchor) return;
      const tag = document.createElement("span");
      tag.className = "history-project";
      tag.textContent = info.name;
      tag.title = `Project: ${info.name}`;
      anchor.after(tag);
    });
  }

  function reset() {
    tagToken += 1;
    selectToken += 1;
    openChatId = null;
    projects = [];
    open = null;
    select.hidden = true;
    select.replaceChildren();
    listBox.replaceChildren();
    filesBox.replaceChildren();
    chatsBox.replaceChildren();
    nameInput.value = "";
    instructionsInput.value = "";
    if (dialog.open) dialog.close();
  }

  openButton.addEventListener("click", openDialog);
  $("#projects-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });

  window.ProjectsUI = Object.freeze({ onConversationChanged, reset, tagChats });
})();
