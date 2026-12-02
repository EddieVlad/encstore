const enc = new TextEncoder();
const dec = new TextDecoder();
const STOPWORDS = new Set(["the","and","for","with","that","this","from","are","was","were","have","has","had","not","but","all","can","her","his","one","our","out","you","your","they","them","then","than","into"]);
const TEXT_EXTENSIONS = new Set([".txt", ".md", ".csv", ".log"]);
let sessionToken = null;
let keys = null;
let currentUser = null;
let knownNodes = [];

const $ = (id) => document.getElementById(id);
function setMessage(text) { $("message").textContent = text; }
function setBusy(busy) {
  for (const id of ["registerBtn", "loginBtn", "uploadBtn", "searchBtn", "listBtn"]) $(id).disabled = busy;
}
function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }
function sortedNodes() {
  return [...knownNodes].sort((a, b) => String(a.node_id).localeCompare(String(b.node_id), undefined, { numeric: true }));
}
function nodeStatusText(status) {
  if (status === "ok" || status === "stored") return "Stored";
  if (status === "uploading") return "Uploading";
  if (status === "missing" || status === "failed") return "Failed";
  if (status === "not-used") return "Not used";
  return "Waiting";
}
function renderNodeGrid(progress = null) {
  const grid = $("nodeGrid");
  if (!grid) return;
  grid.innerHTML = "";
  const targets = progress?.targets || progress?.placements || [];
  const byNode = new Map(targets.map((t) => [t.node_id, t]));
  const nodes = sortedNodes();
  if (!nodes.length) {
    const empty = document.createElement("p");
    empty.className = "hint";
    empty.textContent = "Storage nodes will appear here after the system check.";
    grid.appendChild(empty);
    return;
  }
  for (const node of nodes) {
    const target = byNode.get(node.node_id);
    const status = target ? target.status : (progress && progress.state !== "preparing" ? "not-used" : "waiting");
    const chip = document.createElement("div");
    chip.className = `nodeChip ${status}`;
    const dot = document.createElement("span");
    dot.className = "nodeDot";
    const text = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = node.node_id;
    const detail = document.createElement("small");
    detail.textContent = target ? `${target.unit_label || "Unit"} · ${node.zone || target.zone || ""} · ${nodeStatusText(status)}` : `${node.zone || ""} · ${nodeStatusText(status)}`;
    text.append(title, detail);
    chip.append(dot, text);
    grid.appendChild(chip);
  }
}
function renderUploadProgress(progress) {
  const summary = $("uploadSummary");
  if (!summary) return;
  renderNodeGrid(progress);
  if (!progress) {
    summary.textContent = "Choose a file to see node indicators.";
    return;
  }
  const stored = progress.acks ?? (progress.placements || []).filter((p) => p.stored || p.status === "ok").length;
  const required = progress.required_units ?? (progress.targets || []).length;
  if (progress.state === "complete") {
    summary.textContent = `Uploaded to all required nodes (${stored}/${required} stored).`;
  } else if (progress.state === "degraded") {
    summary.textContent = `Uploaded with warning: ${stored}/${required} required units stored.`;
  } else if (progress.state === "failed") {
    summary.textContent = `Upload failed: ${progress.error || "not enough nodes stored the file"}.`;
  } else if (progress.state === "preparing") {
    summary.textContent = "Encrypting in your browser and sending to the coordinator...";
  } else {
    summary.textContent = `Uploading encrypted units to storage nodes... ${stored}/${required} stored.`;
  }
}
function bytesToB64(bytes) {
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  return btoa(binary);
}
function b64ToBytes(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}
function hex(bytes) { return [...bytes].map((b) => b.toString(16).padStart(2, "0")).join(""); }
async function hkdf(masterKey, info) {
  const bits = await crypto.subtle.deriveBits({ name: "HKDF", hash: "SHA-256", salt: new Uint8Array(32), info: enc.encode(info) }, masterKey, 256);
  return new Uint8Array(bits);
}
async function deriveKeys(password, salt, iterations = 600000) {
  const passwordKey = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, ["deriveBits"]);
  const masterBits = await crypto.subtle.deriveBits({ name: "PBKDF2", salt, iterations, hash: "SHA-256" }, passwordKey, 256);
  const masterKey = await crypto.subtle.importKey("raw", masterBits, "HKDF", false, ["deriveBits"]);
  const [kEnc, kName, kSearch, kAuth] = await Promise.all([
    hkdf(masterKey, "encstore/enc/v1"),
    hkdf(masterKey, "encstore/name/v1"),
    hkdf(masterKey, "encstore/search/v1"),
    hkdf(masterKey, "encstore/auth/v1"),
  ]);
  return {
    kEnc: await crypto.subtle.importKey("raw", kEnc, "AES-GCM", false, ["encrypt", "decrypt"]),
    kName: await crypto.subtle.importKey("raw", kName, "AES-GCM", false, ["encrypt", "decrypt"]),
    kSearch: await crypto.subtle.importKey("raw", kSearch, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]),
    kAuth,
  };
}
async function encryptBlob(key, plaintext, aad) {
  const nonce = crypto.getRandomValues(new Uint8Array(12));
  const ciphertext = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv: nonce, additionalData: aad }, key, plaintext));
  const blob = new Uint8Array(1 + nonce.length + ciphertext.length);
  blob[0] = 1;
  blob.set(nonce, 1);
  blob.set(ciphertext, 1 + nonce.length);
  return blob;
}
async function decryptBlob(key, blob, aad) {
  if (blob.length < 29 || blob[0] !== 1) throw new Error("Invalid encrypted blob format");
  const nonce = blob.slice(1, 13);
  const ciphertext = blob.slice(13);
  return new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: nonce, additionalData: aad }, key, ciphertext));
}
async function tokenForKeyword(keyword) {
  const sig = await crypto.subtle.sign("HMAC", keys.kSearch, enc.encode(keyword));
  return hex(new Uint8Array(sig));
}
function extractKeywords(text) {
  const seen = new Set();
  for (const word of text.toLowerCase().match(/[a-z0-9]+/g) || []) {
    if (word.length >= 3 && !STOPWORDS.has(word)) seen.add(word);
  }
  return [...seen];
}
async function tokensForText(text) {
  const tokens = [];
  for (const word of extractKeywords(text)) tokens.push(await tokenForKeyword(word));
  return tokens;
}
async function tokenForQuery(query) {
  const words = extractKeywords(query);
  if (words.length !== 1) throw new Error("Search uses one exact keyword of at least 3 letters.");
  return tokenForKeyword(words[0]);
}
async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (sessionToken) headers.Authorization = `Bearer ${sessionToken}`;
  if (options.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    let detail = response.statusText;
    try { detail = (await response.json()).detail || detail; } catch {}
    throw new Error(`${response.status}: ${detail}`);
  }
  return response.json();
}
function requireLogin() {
  if (!keys || !sessionToken) throw new Error("Login first.");
}
async function register() {
  const userId = $("userId").value.trim();
  const password = $("password").value;
  if (!userId || !password) throw new Error("Enter a user ID and password.");
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const derived = await deriveKeys(password, salt, 600000);
  await api("/v1/auth/register", { method: "POST", body: JSON.stringify({ user_id: userId, kdf_salt_b64: bytesToB64(salt), kdf_iters: 600000, auth_key_b64: bytesToB64(derived.kAuth) }) });
  setMessage(`Registered ${userId}. Now login.`);
}
async function login() {
  const userId = $("userId").value.trim();
  const password = $("password").value;
  if (!userId || !password) throw new Error("Enter a user ID and password.");
  const params = await api(`/v1/auth/params/${encodeURIComponent(userId)}`);
  keys = await deriveKeys(password, b64ToBytes(params.kdf_salt_b64), params.kdf_iters);
  const result = await api("/v1/auth/login", { method: "POST", body: JSON.stringify({ user_id: userId, auth_key_b64: bytesToB64(keys.kAuth) }) });
  sessionToken = result.session_token;
  currentUser = userId;
  $("authStatus").textContent = `Logged in as ${userId}. Keys stay in this browser tab only.`;
  setMessage("Login successful.");
  await listFiles();
}
async function upload() {
  requireLogin();
  const file = $("fileInput").files[0];
  if (!file) throw new Error("Choose a file first.");
  const data = new Uint8Array(await file.arrayBuffer());
  const fileId = crypto.randomUUID().replaceAll("-", "");
  const aad = enc.encode(fileId);
  const blob = await encryptBlob(keys.kEnc, data, aad);
  const encName = await encryptBlob(keys.kName, enc.encode(file.name), aad);
  const encMeta = await encryptBlob(keys.kName, enc.encode(JSON.stringify({ size: data.length })), aad);
  const suffix = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
  const keywordText = TEXT_EXTENSIONS.has(suffix) ? dec.decode(data) : file.name;
  const tokens = await tokensForText(keywordText);
  await loadHealth();
  renderUploadProgress({ state: "preparing", targets: [], placements: [], acks: 0, required_units: 0 });
  let polling = true;
  const pollProgress = (async () => {
    while (polling) {
      try {
        const progress = await api(`/v1/uploads/${encodeURIComponent(fileId)}/progress`);
        renderUploadProgress(progress);
      } catch {}
      await sleep(250);
    }
  })();
  let result;
  try {
    result = await api("/v1/files", {
      method: "POST",
      headers: { "x-storage-mode": $("modeSelect").value },
      body: JSON.stringify({ file_id: fileId, enc_name_b64: bytesToB64(encName), enc_meta_b64: bytesToB64(encMeta), tokens, blob_b64: bytesToB64(blob) }),
    });
  } finally {
    polling = false;
    await pollProgress;
  }
  renderUploadProgress(result);
  setMessage(`Uploaded ${file.name}\nFile ID: ${result.file_id}\nMode: ${result.mode}\nState: ${result.state}\nStored units: ${result.acks}/${result.required_units}`);
  await listFiles();
}
async function decryptName(item) {
  const nameBytes = await decryptBlob(keys.kName, b64ToBytes(item.enc_name_b64), enc.encode(item.file_id));
  return dec.decode(nameBytes);
}
function renderFiles(items, title) {
  const box = $("results");
  box.innerHTML = "";
  const heading = document.createElement("p");
  heading.className = "hint";
  heading.textContent = title;
  box.appendChild(heading);
  if (!items.length) {
    const empty = document.createElement("p");
    empty.textContent = "No files found.";
    box.appendChild(empty);
    return;
  }
  for (const item of items) {
    const row = document.createElement("div");
    row.className = "fileItem";
    const left = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = item.decryptedName || "Encrypted file";
    const small = document.createElement("small");
    small.textContent = `${item.file_id}${item.mode ? ` · ${item.mode}` : ""}${item.state ? ` · ${item.state}` : ""}`;
    left.append(name, small);
    const actions = document.createElement("div");
    actions.className = "row";
    const nodesBtn = document.createElement("button");
    nodesBtn.textContent = "Nodes";
    nodesBtn.onclick = () => run(() => showPlacements(item.file_id));
    const downloadBtn = document.createElement("button");
    downloadBtn.textContent = "Download";
    downloadBtn.onclick = () => run(() => downloadFile(item.file_id));
    const deleteBtn = document.createElement("button");
    deleteBtn.textContent = "Delete";
    deleteBtn.onclick = () => run(() => deleteFile(item.file_id));
    actions.append(nodesBtn, downloadBtn, deleteBtn);
    row.append(left, actions);
    box.appendChild(row);
  }
}
async function withNames(items) {
  const named = [];
  for (const item of items) named.push({ ...item, decryptedName: await decryptName(item) });
  return named;
}
async function listFiles() {
  requireLogin();
  const items = await withNames(await api("/v1/files"));
  renderFiles(items, `${items.length} file(s) for ${currentUser}`);
}
async function search() {
  requireLogin();
  const token = await tokenForQuery($("searchInput").value);
  const items = await withNames(await api("/v1/search", { method: "POST", body: JSON.stringify({ token }) }));
  renderFiles(items, `${items.length} search result(s)`);
}
async function showPlacements(fileId) {
  requireLogin();
  await loadHealth();
  const progress = await api(`/v1/files/${encodeURIComponent(fileId)}/placements`);
  renderUploadProgress(progress);
  const storedNodes = (progress.placements || []).filter((p) => p.stored).map((p) => `${p.unit_label} on ${p.node_id}`).join(", ");
  setMessage(`Node placement for ${fileId}\nMode: ${progress.mode}\nState: ${progress.state}\nStored: ${storedNodes || "none"}`);
}
async function downloadFile(fileId) {
  requireLogin();
  const body = await api(`/v1/files/${encodeURIComponent(fileId)}`);
  const aad = enc.encode(fileId);
  const name = dec.decode(await decryptBlob(keys.kName, b64ToBytes(body.enc_name_b64), aad));
  const data = await decryptBlob(keys.kEnc, b64ToBytes(body.blob_b64), aad);
  const url = URL.createObjectURL(new Blob([data]));
  const a = document.createElement("a");
  a.href = url;
  a.download = name || "encstore-download";
  a.click();
  URL.revokeObjectURL(url);
  setMessage(`Downloaded and decrypted ${name}.`);
}
async function deleteFile(fileId) {
  requireLogin();
  await api(`/v1/files/${encodeURIComponent(fileId)}`, { method: "DELETE" });
  setMessage(`Deleted ${fileId}.`);
  await listFiles();
}
async function loadHealth() {
  try {
    const health = await api("/admin/health");
    knownNodes = health.nodes || [];
    const up = knownNodes.filter((n) => n.status === "up").length;
    $("systemStatus").textContent = `System up · ${up}/${knownNodes.length} storage nodes up`;
    renderNodeGrid();
  } catch (err) {
    $("systemStatus").textContent = `System check failed: ${err.message}`;
  }
}
async function run(action) {
  setBusy(true);
  try { await action(); }
  catch (err) { setMessage(`Error: ${err.message}`); }
  finally { setBusy(false); }
}
$("registerBtn").onclick = () => run(register);
$("loginBtn").onclick = () => run(login);
$("uploadBtn").onclick = () => run(upload);
$("searchBtn").onclick = () => run(search);
$("listBtn").onclick = () => run(listFiles);
loadHealth();
