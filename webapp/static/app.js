// Cổng quản lý chấm công – giao diện cho nhân viên và admin
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let me = null;            // người dùng đang đăng nhập
let minLen = 4;
let currentTab = null;
let pollTimer = null;
let capTimer = null;

// ------------------------------------------------------------------ tiện ích
async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: {} };
  if (opts.body !== undefined) {
    init.method = opts.method || "POST";
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, init);
  let data = null;
  try { data = await res.json(); } catch (_) { /* không phải JSON */ }
  if (res.status === 401 && !opts.quiet401) { await refreshAuth(); }
  if (!res.ok) {
    const err = new Error((data && data.detail) || `Lỗi ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

function ask(title, msg, { input = false, placeholder = "", yes = "Đồng ý", validate = null } = {}) {
  const d = $("#askDialog");
  $("#askTitle").textContent = title;
  $("#askMsg").textContent = msg;
  $("#askYes").textContent = yes;
  $("#askErr").textContent = "";
  const inp = $("#askInput");
  inp.classList.toggle("hidden", !input);
  inp.value = "";
  inp.placeholder = placeholder;
  return new Promise((resolve) => {
    const done = (v) => { d.close(); cleanup(); resolve(v); };
    const onYes = () => {
      if (input && validate) {
        const e = validate(inp.value);
        if (e) { $("#askErr").textContent = e; return; }
      }
      done(input ? inp.value : true);
    };
    const onNo = () => done(null);
    const onKey = (e) => { if (e.key === "Enter") { e.preventDefault(); onYes(); } };
    const cleanup = () => {
      $("#askYes").removeEventListener("click", onYes);
      $("#askNo").removeEventListener("click", onNo);
      inp.removeEventListener("keydown", onKey);
      d.removeEventListener("cancel", onNo);
    };
    $("#askYes").addEventListener("click", onYes);
    $("#askNo").addEventListener("click", onNo);
    inp.addEventListener("keydown", onKey);
    d.addEventListener("cancel", onNo);
    d.showModal();
    if (input) inp.focus();
  });
}

const typePill = (t) => `<span class="pill ${t === "Vào" ? "in" : "out"}">${esc(t)}</span>`;
const emptyRow = (cols, text) => `<tr class="empty"><td colspan="${cols}">${esc(text)}</td></tr>`;

// ------------------------------------------------------------------ đăng nhập
function showAuth(form) {
  $("#appView").classList.add("hidden");
  $("#authView").classList.remove("hidden");
  for (const f of ["#loginForm", "#setupForm", "#changeForm"]) $(f).classList.toggle("hidden", f !== form);
  const first = $(form).querySelector("input");
  if (first) setTimeout(() => first.focus(), 30);
}

async function refreshAuth() {
  const st = await api("/api/auth/state", { quiet401: true });
  minLen = st.min_length;
  me = st.user;
  if (!st.has_admin) return showAuth("#setupForm");
  if (!me) { stopPolling(); return showAuth("#loginForm"); }
  if (me.must_change) {
    $("#cMsg").textContent = "Đây là lần đăng nhập đầu tiên (hoặc mật khẩu vừa được admin đặt lại). Hãy đổi sang mật khẩu của riêng bạn.";
    $("#cCancel").classList.add("hidden");
    return showAuth("#changeForm");
  }
  showApp();
}

$("#loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("#lErr").textContent = "";
  try {
    await api("/api/auth/login", { body: { username: $("#lUser").value, password: $("#lPass").value }, quiet401: true });
    $("#lPass").value = "";
    await refreshAuth();
  } catch (err) { $("#lErr").textContent = err.message; }
});

$("#setupForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const p1 = $("#sPass1").value, p2 = $("#sPass2").value;
  if (p1.length < minLen) { $("#sErr").textContent = `Mật khẩu phải có ít nhất ${minLen} ký tự.`; return; }
  if (p1 !== p2) { $("#sErr").textContent = "Hai lần nhập không khớp."; return; }
  try {
    await api("/api/auth/setup", { body: { username: $("#sUser").value, password: p1 } });
    await refreshAuth();
  } catch (err) { $("#sErr").textContent = err.message; }
});

$("#changeForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const n1 = $("#cNew1").value, n2 = $("#cNew2").value;
  if (n1.length < minLen) { $("#cErr").textContent = `Mật khẩu phải có ít nhất ${minLen} ký tự.`; return; }
  if (n1 !== n2) { $("#cErr").textContent = "Hai lần nhập không khớp."; return; }
  try {
    await api("/api/auth/change-password", { body: { old_password: $("#cOld").value, new_password: n1 } });
    for (const id of ["#cOld", "#cNew1", "#cNew2"]) $(id).value = "";
    $("#cErr").textContent = "";
    toast("Đã đổi mật khẩu");
    await refreshAuth();
  } catch (err) { $("#cErr").textContent = err.message; }
});

$("#pwBtn").addEventListener("click", () => {
  $("#cMsg").textContent = "Đổi mật khẩu đăng nhập của bạn.";
  $("#cCancel").classList.remove("hidden");
  showAuth("#changeForm");
});
$("#cCancel").addEventListener("click", () => showApp());

$("#logoutBtn").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST", quiet401: true });
  me = null;
  stopPolling();
  showAuth("#loginForm");
});

// ------------------------------------------------------------------ khung ứng dụng
const TABS = {
  employee: [["me", "Lịch sử của tôi"]],
  admin: [["overview", "Tổng quan"], ["history", "Lịch sử"], ["faces", "Khuôn mặt"], ["users", "Tài khoản"]],
};

function showApp() {
  $("#authView").classList.add("hidden");
  $("#appView").classList.remove("hidden");
  const isAdmin = me.role === "admin";
  $("#userChip").textContent = isAdmin ? `Admin · ${me.username}` : `${me.display_name} · Nhân viên`;
  $("#userChip").className = `chip ${isAdmin ? "ok" : ""}`;
  $("#tabs").innerHTML = TABS[me.role].map(([id, label]) => `<button class="tab" data-tab="${id}">${label}</button>`).join("");
  document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => openTab(b.dataset.tab)));
  const keep = TABS[me.role].some(([id]) => id === currentTab);
  openTab(keep ? currentTab : TABS[me.role][0][0]);
  startPolling();
}

function openTab(id) {
  currentTab = id;
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === id));
  document.querySelectorAll(".page").forEach((p) => p.classList.toggle("active", p.id === `tab-${id}`));
  ({ me: loadMine, overview: loadOverview, history: loadHistory, faces: loadFaces, users: loadUsers }[id] || (() => {}))();
}

function startPolling() {
  stopPolling();
  pollTimer = setInterval(() => {
    if (document.hidden || !me) return;
    if (currentTab === "overview") loadOverview();
    else if (currentTab === "faces" && trainRunning) loadModel();
  }, 2000);
}
function stopPolling() { if (pollTimer) clearInterval(pollTimer); pollTimer = null; }

// ------------------------------------------------------------------ nhân viên
async function loadMine() {
  $("#meName").textContent = me.display_name;
  const q = new URLSearchParams({ month: $("#meMonth").value, date: $("#meDate").value });
  try {
    const data = await api(`/api/me/history?${q}`);
    $("#meCount").textContent = `${data.total} lượt`;
    $("#meBody").innerHTML = data.rows.length
      ? data.rows.map((r) => `<tr><td class="num">${esc(r.timestamp.slice(0, 10))}</td><td class="num mono">${esc(r.timestamp.slice(11))}</td><td>${typePill(r.type)}</td></tr>`).join("")
      : emptyRow(3, "Chưa có lượt chấm công nào trong khoảng này.");
  } catch (err) { toast(err.message, "error"); }
}
$("#meFilter").addEventListener("click", loadMine);
$("#meMonth").addEventListener("change", () => { $("#meDate").value = ""; loadMine(); });
$("#meDate").addEventListener("change", () => { $("#meMonth").value = ""; loadMine(); });
$("#meReset").addEventListener("click", () => { $("#meMonth").value = ""; $("#meDate").value = ""; loadMine(); });
$("#meExport").addEventListener("click", () => {
  const q = new URLSearchParams({ month: $("#meMonth").value, date: $("#meDate").value });
  location.href = `/api/me/history.csv?${q}`;
});

// ------------------------------------------------------------------ admin: tổng quan
const MODE_TEXT = { attendance: "Đang điểm danh", capture: "Đang chụp ảnh đăng ký", starting: "Đang khởi động", error: "Lỗi", offline: "Chưa chạy" };

async function loadOverview() {
  try {
    const d = await api("/api/overview");
    $("#ovTotal").textContent = d.today.total;
    $("#ovIn").textContent = d.today.in;
    $("#ovOut").textContent = d.today.out;
    $("#ovPresent").textContent = `${d.today.present}/${d.today.people}`;
    $("#ovRecent").innerHTML = d.recent.length
      ? d.recent.map((r) => `<li><span class="who">${esc(r.name)}</span>${typePill(r.type)}<time>${esc(r.timestamp.slice(11))}<br>${esc(r.timestamp.slice(0, 10))}</time></li>`).join("")
      : `<li class="muted">Chưa có lượt chấm công nào.</li>`;
    const k = d.kiosk;
    const level = k.mode === "offline" ? "offline" : (k.level || "info");
    $("#kStatus").className = `status ${level}`;
    $("#kStatusText").textContent = `${MODE_TEXT[k.mode] || k.mode}${k.status ? " – " + k.status : ""}`;
    const on = k.mode !== "offline";
    $("#kFps").textContent = on ? k.fps.toFixed(1) : "--";
    $("#kMs").textContent = on ? `${k.recog_ms} ms` : "--";
    $("#kRate").textContent = on ? k.recog_per_s.toFixed(1) : "--";
    $("#kEnc").textContent = on ? k.encodings : "--";
  } catch (err) { if (err.status !== 401) toast(err.message, "error"); }
}

// ------------------------------------------------------------------ admin: lịch sử
function histQuery() { return new URLSearchParams({ name: $("#hName").value.trim(), date: $("#hDate").value }); }

async function loadHistory() {
  try {
    const rows = await api(`/api/history?${histQuery()}`);
    $("#histBody").innerHTML = rows.length
      ? rows.map((r) => `<tr><td class="num">${r.id}</td><td>${esc(r.name)}</td><td class="num mono">${esc(r.timestamp)}</td><td>${typePill(r.type)}</td></tr>`).join("")
      : emptyRow(4, "Không có bản ghi.");
    $("#histCount").textContent = `${rows.length} bản ghi`;
  } catch (err) { toast(err.message, "error"); }
}
$("#hFilter").addEventListener("click", loadHistory);
$("#hName").addEventListener("keydown", (e) => { if (e.key === "Enter") loadHistory(); });
$("#hReset").addEventListener("click", () => { $("#hName").value = ""; $("#hDate").value = ""; loadHistory(); });
$("#hExport").addEventListener("click", () => { location.href = `/api/history.csv?${histQuery()}`; });
$("#hClear").addEventListener("click", async () => {
  const ok = await ask("Xóa toàn bộ lịch sử?", "Toàn bộ bản ghi chấm công sẽ bị xóa và không khôi phục được.\nNên xuất CSV trước khi xóa.", { yes: "Xóa" });
  if (!ok) return;
  try { await api("/api/history", { method: "DELETE" }); toast("Đã xóa lịch sử"); loadHistory(); }
  catch (err) { toast(err.message, "error"); }
});

// ------------------------------------------------------------------ admin: khuôn mặt
let trainRunning = false;

async function loadFaces() { await Promise.all([loadPeople(), loadModel()]); }

async function loadPeople() {
  try {
    const list = await api("/api/people");
    $("#peopleCount").textContent = `${list.length} người`;
    $("#peopleBody").innerHTML = list.length
      ? list.map((p) => `<tr>
          <td class="mono">${esc(p.raw_name)}</td><td>${esc(p.display_name)}</td><td class="num">${p.image_count}</td>
          <td>${p.account ? `<span class="pill emp">${esc(p.account)}</span>` : `<span class="muted small">chưa có</span>`}</td>
          <td class="actions">
            <button class="link" data-act="edit" data-raw="${esc(p.raw_name)}" data-disp="${esc(p.display_name)}">Sửa</button>
            <button class="link" data-act="cap" data-raw="${esc(p.raw_name)}" data-disp="${esc(p.display_name)}">Chụp ảnh</button>
            <button class="link danger" data-act="del" data-raw="${esc(p.raw_name)}" data-disp="${esc(p.display_name)}">Xóa</button>
          </td></tr>`).join("")
      : emptyRow(5, "Chưa có ai được đăng ký.");
  } catch (err) { toast(err.message, "error"); }
}

$("#peopleBody").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  const { act, raw, disp } = b.dataset;
  if (act === "edit") { $("#fRaw").value = raw; $("#fDisp").value = disp; $("#fDisp").focus(); }
  if (act === "cap") openCapture(raw, disp);
  if (act === "del") {
    const ok = await ask(`Xóa ${disp}?`, "Ảnh được chuyển sang deleted_dataset/ để có thể khôi phục. Tài khoản nhân viên của người này cũng bị xóa.\nHãy train lại model sau khi xóa.", { yes: "Xóa" });
    if (!ok) return;
    try { await api(`/api/people/${encodeURIComponent(raw)}`, { method: "DELETE" }); toast(`Đã xóa ${disp}`); loadPeople(); }
    catch (err) { toast(err.message, "error"); }
  }
});

async function savePerson() {
  const raw = $("#fRaw").value.trim();
  if (!raw) { toast("Hãy nhập mã người", "error"); return null; }
  const r = await api("/api/people", { body: { raw_name: raw, display_name: $("#fDisp").value.trim() } });
  $("#fRaw").value = r.raw_name;
  $("#fDisp").value = r.display_name;
  return r;
}
$("#fSave").addEventListener("click", async () => {
  try { const r = await savePerson(); if (r) { toast(`Đã lưu ${r.display_name}`); loadPeople(); } }
  catch (err) { toast(err.message, "error"); }
});
$("#fCapture").addEventListener("click", async () => {
  try { const r = await savePerson(); if (r) { loadPeople(); openCapture(r.raw_name, r.display_name); } }
  catch (err) { toast(err.message, "error"); }
});
$("#fClear").addEventListener("click", () => { $("#fRaw").value = ""; $("#fDisp").value = ""; });

async function openCapture(raw, disp) {
  try { await api("/api/capture/start", { body: { raw_name: raw } }); }
  catch (err) { toast(err.message, "error"); return; }
  $("#capName").textContent = disp;
  $("#capInfo").textContent = "Đang chờ hình…";
  const img = $("#capVideo");
  const refresh = () => { img.src = `/api/capture/preview.jpg?t=${Date.now()}`; };
  refresh();
  capTimer = setInterval(refresh, 350);
  $("#capDialog").showModal();
}
async function snap() {
  $("#capSnap").disabled = true;
  try { const r = await api("/api/capture/snap", { method: "POST" }); $("#capInfo").textContent = `Đã lưu ${r.file} – tổng ${r.count} ảnh`; }
  catch (err) { $("#capInfo").textContent = err.message; }
  finally { $("#capSnap").disabled = false; }
}
async function closeCapture() {
  clearInterval(capTimer);
  capTimer = null;
  if ($("#capDialog").open) $("#capDialog").close();
  try { await api("/api/capture/stop", { method: "POST" }); } catch (_) { /* bỏ qua */ }
  loadPeople();
  toast("Nhớ train lại model sau khi chụp ảnh");
}
$("#capSnap").addEventListener("click", snap);
$("#capDone").addEventListener("click", closeCapture);
$("#capDialog").addEventListener("cancel", (e) => { e.preventDefault(); closeCapture(); });
$("#capDialog").addEventListener("keydown", (e) => { if (e.code === "Space") { e.preventDefault(); snap(); } });

async function loadModel() {
  try {
    const d = await api("/api/overview");
    const m = d.model;
    $("#modelInfo").innerHTML = m.exists
      ? `Encoding: <b>${m.encodings ?? "?"}</b> · Số người: <b>${m.people ?? "?"}</b><br>Cập nhật: <b>${esc(m.updated_at || "?")}</b>`
      : "Chưa có model. Hãy chụp ảnh rồi train.";
    const t = d.train;
    trainRunning = t.running;
    $("#trainBtn").disabled = t.running;
    const box = $("#trainMsg");
    box.classList.toggle("hidden", !t.message);
    box.className = `train-msg${t.message ? "" : " hidden"}${t.ok === true ? " ok" : t.ok === false ? " fail" : ""}`;
    box.textContent = t.message;
  } catch (err) { if (err.status !== 401) toast(err.message, "error"); }
}
$("#trainBtn").addEventListener("click", async () => {
  try { await api("/api/train", { method: "POST" }); trainRunning = true; loadModel(); }
  catch (err) { toast(err.message, "error"); }
});

// ------------------------------------------------------------------ admin: tài khoản
async function loadUsers() {
  try {
    const [users, people] = await Promise.all([api("/api/users"), api("/api/people")]);
    const free = people.filter((p) => !p.account);
    $("#uPerson").innerHTML = free.length
      ? free.map((p) => `<option value="${esc(p.raw_name)}">${esc(p.display_name)} (${esc(p.raw_name)})</option>`).join("")
      : `<option value="">Tất cả đã có tài khoản</option>`;
    $("#userCount").textContent = `${users.length}`;
    $("#userBody").innerHTML = users.map((u) => `<tr>
        <td class="mono">${esc(u.username)}</td>
        <td><span class="pill ${u.role === "admin" ? "admin" : "emp"}">${u.role === "admin" ? "Admin" : "Nhân viên"}</span></td>
        <td>${u.role === "admin" ? `<span class="muted">—</span>` : esc(u.display_name)}</td>
        <td>${u.must_change ? `<span class="chip warn">Chờ đổi mật khẩu</span>` : `<span class="muted small">Đang dùng</span>`}</td>
        <td class="actions">
          <button class="link" data-act="reset" data-u="${esc(u.username)}">Đặt lại mật khẩu</button>
          ${u.username === me.username ? "" : `<button class="link danger" data-act="del" data-u="${esc(u.username)}">Xóa</button>`}
        </td></tr>`).join("");
  } catch (err) { toast(err.message, "error"); }
}

$("#uRole").addEventListener("change", () => $("#uPersonWrap").classList.toggle("hidden", $("#uRole").value !== "employee"));
$("#uCreate").addEventListener("click", async () => {
  const role = $("#uRole").value;
  try {
    await api("/api/users", { body: { username: $("#uName").value.trim(), password: $("#uPass").value, role, raw_name: role === "employee" ? $("#uPerson").value : "" } });
    toast(`Đã tạo tài khoản ${$("#uName").value.trim()}`);
    $("#uName").value = ""; $("#uPass").value = "";
    loadUsers();
  } catch (err) { toast(err.message, "error"); }
});
$("#userBody").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  const u = b.dataset.u;
  if (b.dataset.act === "reset") {
    const pw = await ask(`Đặt lại mật khẩu cho ${u}`, "Người dùng sẽ phải đổi mật khẩu này ở lần đăng nhập tiếp theo.", {
      input: true, placeholder: "Mật khẩu mới", yes: "Đặt lại",
      validate: (v) => (v.length < minLen ? `Mật khẩu phải có ít nhất ${minLen} ký tự.` : null),
    });
    if (pw === null) return;
    try { await api(`/api/users/${encodeURIComponent(u)}/reset`, { body: { password: pw } }); toast(`Đã đặt lại mật khẩu cho ${u}`); loadUsers(); }
    catch (err) { toast(err.message, "error"); }
  }
  if (b.dataset.act === "del") {
    const ok = await ask(`Xóa tài khoản ${u}?`, "Lịch sử chấm công của người này vẫn được giữ.", { yes: "Xóa" });
    if (!ok) return;
    try { await api(`/api/users/${encodeURIComponent(u)}`, { method: "DELETE" }); toast(`Đã xóa ${u}`); loadUsers(); }
    catch (err) { toast(err.message, "error"); }
  }
});

// ------------------------------------------------------------------ giữ phiên khi đang thao tác
let lastActivity = Date.now();
["click", "keydown"].forEach((ev) => document.addEventListener(ev, () => { lastActivity = Date.now(); }));
setInterval(() => {
  if (me && Date.now() - lastActivity < 60000) api("/api/auth/ping", { method: "POST" }).catch(() => {});
}, 60000);

refreshAuth();
