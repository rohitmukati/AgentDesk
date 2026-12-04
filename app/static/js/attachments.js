// Attach files and images to a chat message: a button, drag-and-drop and paste, shown as removable chips above the send row.
//
// The server (app/core/attachments.py) is the authority on what is accepted: it re-checks type, magic bytes and size. The
// limits below only give an early, friendly message, so keep them equal to the server defaults.
// Names are untrusted text and are only ever written with textContent.
(() => {
  "use strict";

  const input = document.querySelector("#attach-input");
  const button = document.querySelector("#attach-button");
  const chips = document.querySelector("#attachment-chips");
  const form = document.querySelector("#query-form");
  const textarea = document.querySelector("#query-input");
  if (!input || !button || !chips || !form) return;

  const MAX_COUNT = 4;
  const MAX_BYTES = { image: 5_000_000, pdf: 10_000_000, text: 300_000 };
  const MAX_TOTAL = 12_000_000;
  const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];
  const TEXT_EXT = new Set(["txt", "md", "markdown", "csv", "tsv", "json", "jsonl", "yaml", "yml", "xml", "html", "css", "js", "ts",
    "tsx", "jsx", "py", "java", "c", "h", "cpp", "go", "rs", "rb", "php", "sh", "sql", "toml", "ini", "log", "cfg", "env"]);
  const TEXT_MIME = ["application/json", "application/xml", "application/x-yaml", "application/yaml"];

  let items = [];   // { id, name, mime_type, size, data (base64), kind, thumb }
  let counter = 0;

  const toast = (message) => window.AppBridge?.showToast(message, "error");
  const ext = (name) => (name.includes(".") ? name.split(".").pop().toLowerCase() : "");
  const size = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`);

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

  async function add(fileList) {
    for (const file of Array.from(fileList || [])) {
      if (items.length >= MAX_COUNT) { toast(`You can attach at most ${MAX_COUNT} files to one message.`); break; }
      const kind = kindOf(file);
      if (!kind) { toast(`“${file.name}” is not supported. Attach images (PNG, JPEG, WebP), PDFs or text files.`); continue; }
      if (file.size > MAX_BYTES[kind]) { toast(`“${file.name}” is too large (limit ${size(MAX_BYTES[kind])} for this type).`); continue; }
      if (items.reduce((sum, item) => sum + item.size, 0) + file.size > MAX_TOTAL) { toast(`Attachments may be at most ${size(MAX_TOTAL)} in total.`); continue; }
      if (file.size === 0) { toast(`“${file.name}” is empty.`); continue; }
      try {
        const data = await toBase64(file);
        const mime = kind === "pdf" ? "application/pdf" : (file.type || "text/plain");
        items.push({ id: ++counter, name: file.name, mime_type: mime, size: file.size, data, kind,
                     thumb: kind === "image" ? URL.createObjectURL(file) : "" });
      } catch (error) {
        toast(error instanceof Error ? error.message : "Could not read the file.");
      }
    }
    render();
  }

  function chip(item, removable) {
    const el = document.createElement("span");
    el.className = "attachment-chip";
    el.title = `${item.name} · ${size(item.size)}`;
    if (item.thumb) {
      const img = document.createElement("img");
      img.className = "attachment-thumb";
      img.alt = "";
      img.src = item.thumb;
      el.append(img);
    } else {
      const tag = document.createElement("span");
      tag.className = "attachment-kind";
      tag.textContent = item.kind === "pdf" ? "PDF" : (ext(item.name) || "txt").slice(0, 4).toUpperCase();
      el.append(tag);
    }
    const label = document.createElement("span");
    label.className = "attachment-name";
    label.textContent = item.name;
    const meta = document.createElement("span");
    meta.className = "attachment-size";
    meta.textContent = size(item.size);
    el.append(label, meta);
    if (removable) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "attachment-remove";
      remove.setAttribute("aria-label", `Remove ${item.name}`);
      remove.textContent = "×";
      remove.addEventListener("click", () => {
        if (item.thumb) URL.revokeObjectURL(item.thumb);
        items = items.filter((other) => other.id !== item.id);
        render();
      });
      el.append(remove);
    }
    return el;
  }

  function render() {
    chips.replaceChildren(...items.map((item) => chip(item, true)));
    chips.hidden = items.length === 0;
    button.classList.toggle("has-files", items.length > 0);
  }

  // Chips for a sent message (name / mime_type / size only: the server never sends file content back).
  function sentChips(list) {
    const wrap = document.createElement("div");
    wrap.className = "message-attachments";
    (list || []).forEach((file) => {
      const kind = file.mime_type === "application/pdf" ? "pdf" : IMAGE_TYPES.includes(file.mime_type) ? "image" : "text";
      wrap.append(chip({ name: String(file.name || "file"), size: Number(file.size) || 0, kind, thumb: "" }, false));
    });
    return wrap;
  }

  button.addEventListener("click", () => input.click());
  input.addEventListener("change", async () => { await add(input.files); input.value = ""; });

  // Drag and drop onto the composer.
  ["dragenter", "dragover"].forEach((name) => form.addEventListener(name, (event) => {
    if (!event.dataTransfer || !Array.from(event.dataTransfer.types || []).includes("Files")) return;
    event.preventDefault();
    form.classList.add("is-dropping");
  }));
  ["dragleave", "drop"].forEach((name) => form.addEventListener(name, () => form.classList.remove("is-dropping")));
  form.addEventListener("drop", (event) => {
    if (!event.dataTransfer?.files?.length) return;
    event.preventDefault();
    add(event.dataTransfer.files);
  });
  // Paste a screenshot or copied file straight into the message box.
  textarea?.addEventListener("paste", (event) => {
    const files = Array.from(event.clipboardData?.files || []);
    if (!files.length) return;
    event.preventDefault();
    add(files);
  });

  window.AttachmentsUI = Object.freeze({
    /** The attachments in the shape the API expects. The send flow reads them and calls clear() once the request is accepted. */
    peek: () => items.map(({ name, mime_type, data }) => ({ name, mime_type, data })),
    info: () => items.map(({ name, mime_type, size: bytes }) => ({ name, mime_type, size: bytes })),
    count: () => items.length,
    clear() { items.forEach((item) => item.thumb && URL.revokeObjectURL(item.thumb)); items = []; render(); },
    chips: sentChips,
  });
})();
