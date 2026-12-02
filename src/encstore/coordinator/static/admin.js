const $ = (id) => document.getElementById(id);
let selectedFileId = null;

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = response.statusText;
    try { detail = (await response.json()).detail || detail; } catch {}
    throw new Error(`${response.status}: ${detail}`);
  }
  return response.json();
}

function formatBytes(bytes) {
  if (bytes === null || bytes === undefined) return "unknown";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function shortId(fileId) {
  return fileId.length > 14 ? `${fileId.slice(0, 8)}...${fileId.slice(-6)}` : fileId;
}

function renderSummary(summary) {
  const box = $("summaryGrid");
  box.innerHTML = "";
  const cards = [
    ["Live nodes", `${summary.nodes_live}/${summary.nodes_registered}`],
    ["Uploaded files", summary.files],
    ["Complete files", summary.complete_files],
    ["Ciphertext stored", formatBytes(summary.ciphertext_bytes)],
  ];
  for (const [label, value] of cards) {
    const card = document.createElement("div");
    card.className = "statCard";
    const small = document.createElement("small");
    small.textContent = label;
    const strong = document.createElement("strong");
    strong.textContent = value;
    card.append(small, strong);
    box.appendChild(card);
  }
}

function renderAutoRepair(autoRepair) {
  const status = $("autoRepairStatus");
  if (!autoRepair) {
    status.textContent = "Auto repair status unavailable.";
    return;
  }
  const last = autoRepair.last_result;
  const lastText = last ? `last run repaired ${last.units_repaired} unit(s)` : "waiting for first run";
  status.textContent = autoRepair.enabled
    ? `Auto repair: on, checks every ${autoRepair.interval_s}s · ${lastText}`
    : "Auto repair: off";
}

function renderNodes(nodes) {
  const grid = $("adminNodeGrid");
  grid.innerHTML = "";
  for (const node of nodes) {
    const chip = document.createElement("div");
    chip.className = `nodeChip ${node.live_status === "up" ? "ok" : "missing"}`;
    const dot = document.createElement("span");
    dot.className = "nodeDot";
    const text = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = node.node_id;
    const detail = document.createElement("small");
    detail.textContent = `${node.zone} · live: ${node.live_status} · stored units: ${node.stored_units} · used: ${formatBytes(node.used_bytes)}`;
    text.append(title, detail);
    chip.append(dot, text);
    grid.appendChild(chip);
  }
}

function placementText(placements) {
  return placements.map((p) => `${p.unit_label} on ${p.node_id} (${p.status})`).join(", ");
}

function renderFiles(files) {
  const box = $("adminFiles");
  box.innerHTML = "";
  if (!files.length) {
    const empty = document.createElement("p");
    empty.textContent = "No uploaded files yet. Upload a file in the user frontend, then refresh this page.";
    box.appendChild(empty);
    return;
  }
  for (const file of files) {
    const row = document.createElement("div");
    row.className = "adminFile";
    const left = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = shortId(file.file_id);
    const meta = document.createElement("small");
    meta.textContent = `owner: ${file.owner_id} · ${file.mode} · ${file.state} · ciphertext: ${formatBytes(file.size_cipher)} · tokens: ${file.token_count}`;
    const placements = document.createElement("small");
    placements.textContent = placementText(file.placements);
    const preview = document.createElement("small");
    preview.textContent = `encrypted name preview: ${file.enc_name_preview}...`;
    left.append(title, meta, placements, preview);
    const button = document.createElement("button");
    button.textContent = "Inspect ciphertext";
    button.onclick = () => inspectFile(file.file_id).catch((err) => setDetailError(err));
    row.append(left, button);
    box.appendChild(row);
  }
}

function addDetailLine(parent, label, value) {
  const p = document.createElement("p");
  const strong = document.createElement("strong");
  strong.textContent = `${label}: `;
  const span = document.createElement("span");
  span.textContent = value;
  p.append(strong, span);
  parent.appendChild(p);
}

function addCodeBlock(parent, label, value) {
  const p = document.createElement("p");
  const strong = document.createElement("strong");
  strong.textContent = label;
  const pre = document.createElement("pre");
  pre.className = "mono";
  pre.textContent = value;
  parent.append(p, pre);
}

function setDetailError(err) {
  $("detailPanel").textContent = `Error: ${err.message}`;
}

async function inspectFile(fileId) {
  selectedFileId = fileId;
  const panel = $("detailPanel");
  panel.textContent = "Loading ciphertext preview...";
  const data = await api(`/admin/files/${encodeURIComponent(fileId)}/ciphertext-preview`);
  panel.innerHTML = "";
  addDetailLine(panel, "File ID", data.file_id);
  addDetailLine(panel, "Mode and state", `${data.mode} · ${data.state}`);
  addDetailLine(panel, "Stored unit", `${data.unit.unit_label} on ${data.unit.node_id} (${data.unit.zone})`);
  addDetailLine(panel, "Unit size", formatBytes(data.unit_size));
  addDetailLine(panel, "Ciphertext checksum", data.checksum_prefix);
  addDetailLine(panel, "Keyword tokens", `${data.token_count} token(s): ${data.token_prefixes.join(", ")}`);
  addCodeBlock(panel, "Encrypted file name preview", `${data.enc_name_preview}...`);
  addCodeBlock(panel, "Stored ciphertext unit preview (hex)", data.hex_preview);
  addCodeBlock(panel, "Stored ciphertext unit preview (base64)", data.base64_preview);
  addDetailLine(panel, "Placements", placementText(data.placements));
  const note = document.createElement("p");
  note.className = "hint";
  note.textContent = data.note;
  panel.appendChild(note);
}

async function loadDashboard() {
  const data = await api("/admin/dashboard");
  $("adminStatus").textContent = `Coordinator up · ${data.summary.nodes_live}/${data.summary.nodes_registered} live nodes · ${data.summary.files} file(s)`;
  renderSummary(data.summary);
  renderAutoRepair(data.auto_repair);
  renderNodes(data.nodes);
  renderFiles(data.files);
  if (selectedFileId && data.files.some((f) => f.file_id === selectedFileId)) {
    await inspectFile(selectedFileId);
  }
}

$("refreshBtn").onclick = () => loadDashboard().catch((err) => { $("adminStatus").textContent = `Error: ${err.message}`; });
$("repairBtn").onclick = async () => {
  $("autoRepairStatus").textContent = "Repair running...";
  try {
    await api("/admin/repair/run", { method: "POST" });
    await loadDashboard();
  } catch (err) {
    $("adminStatus").textContent = `Error: ${err.message}`;
  }
};
loadDashboard().catch((err) => { $("adminStatus").textContent = `Error: ${err.message}`; });
setInterval(() => loadDashboard().catch(() => {}), 5000);
