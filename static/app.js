// Giao diện GenWay Video: form tạo video bên trái, tiến độ + danh sách bên phải. Không cần build.
const $ = (id) => document.getElementById(id);
const POLL_ACTIVE = 4000;   // hỏi tiến độ từng video đang tạo
const POLL_LIST = 30000;    // xem có video mới tạo ở nơi khác (trang GenWay, app khác)

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c != null));
  return node;
}

async function api(path, { method = "GET", json, body } = {}) {
  let r;
  try {
    r = await fetch("/api" + path, {
      method, body: json ? JSON.stringify(json) : body, headers: json ? { "Content-Type": "application/json" } : {},
    });
  } catch {
    throw Object.assign(new Error("Không gọi được app: ./run.sh còn chạy không?"), { uncertain: true });
  }
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    const error = Object.assign(new Error(data?.message || `App báo lỗi ${r.status}`),
      { code: data?.code, uncertain: data?.uncertain ?? r.status >= 500 });
    if (["no_key", "invalid_api_key"].includes(error.code) && path !== "/key") showKeyForm(error.code === "no_key" ? "" : error.message);
    throw error;
  }
  return data;
}

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 4000);
}

// ---- API key + số dư ----

let started = false;

function showKeyForm(message = "") {
  $("key-form").hidden = false;
  $("main").hidden = true;
  $("key-cancel").hidden = !started;
  $("key-error").textContent = message;
}

function showAccount(a) {
  $("account").hidden = false;
  $("credits").textContent = a.credits == null ? "" : `${a.credits.toLocaleString("vi")} credit`;
  $("credits").title = a.expires_at ? `Hết hạn ${new Date(a.expires_at).toLocaleDateString("vi")}` : "";
}

const refreshAccount = () => api("/account").then(showAccount).catch(() => {});

$("change-key").onclick = () => { showKeyForm(); $("key").focus(); };
$("key-cancel").onclick = () => { $("key-form").hidden = true; $("main").hidden = false; };
$("key-form").onsubmit = async (e) => {
  e.preventDefault();
  const button = e.submitter ?? e.target.querySelector(".primary");
  button.disabled = true;
  $("key-error").textContent = "";
  try {
    await api("/key", { method: "PUT", json: { key: $("key").value } });
    location.reload();
  } catch (error) {
    $("key-error").textContent = error.message;
  }
  button.disabled = false;
};

// ---- form tạo video (nhớ trong trình duyệt để tải lại trang không mất) ----

const FORM = "genway-form", UNCONFIRMED = "genway-unconfirmed";
const load = (key) => { try { return JSON.parse(localStorage.getItem(key)); } catch { return null; } };

let models = [];
let refs = [];              // {id, url, preview, loading}: thứ tự = @Image1, @Image2…
let choice = {};            // tùy chọn đã chọn, giữ khi đổi model nếu model mới cũng có
let price;                  // undefined = đang hỏi, null = GenWay sẽ từ chối, số = credit
let sending = false;

const model = () => models.find((m) => m.id === $("model").value);
const usedRefs = () => (model()?.max_references ? refs : []);

function output() {
  const out = {};
  for (const [name, option] of Object.entries(model()?.options ?? {})) {
    out[name] = option.values.includes(choice[name]) ? choice[name] : option.default;
  }
  return out;
}

function saveForm() {
  localStorage.setItem(FORM, JSON.stringify({
    prompt: $("prompt").value, model: $("model").value, choice,
    refs: refs.filter((r) => r.id).map(({ id, url }) => ({ id, url })),
  }));
}

const LABELS = { durationS: "Độ dài", aspect: "Khung hình", resolution: "Độ phân giải", audio: "Âm thanh" };
const valueLabel = (name, v) => (name === "durationS" ? `${v} giây` : name === "audio" ? (v ? "Có" : "Không") : String(v));

function renderOptions() {
  $("options").querySelectorAll("label:not(.wide)").forEach((n) => n.remove());
  const current = output();
  for (const [name, option] of Object.entries(model()?.options ?? {})) {
    if (option.values.length < 2) continue;    // chỉ có một mức thì không cần chọn
    const select = el("select", { name }, ...option.values.map((v, i) =>
      el("option", { value: i, textContent: valueLabel(name, v), selected: v === current[name] })));
    select.onchange = () => { choice[name] = option.values[select.value]; changed(); };
    $("options").append(el("label", {}, LABELS[name], select));
  }
}

function renderRefs() {
  const max = model()?.max_references ?? 0;
  $("refs-block").hidden = !max;
  $("refs-none").hidden = !!max;
  $("refs-count").textContent = `${refs.length} / ${max}`;
  $("refs").replaceChildren(...refs.map((ref, i) => {
    const name = `@Image${i + 1}`;
    return el("div", { className: "ref" + (ref.loading ? " loading" : "") },
      el("button", { type: "button", className: "pick", title: `Chèn ${name} vào prompt`, ariaLabel: `Chèn ${name} vào prompt`, onclick: () => insert(name) },
        el("img", { src: ref.preview || ref.url, alt: "" })),
      el("span", { className: "name", textContent: ref.loading ? "Đang tải…" : name }),
      el("button", { type: "button", className: "remove", textContent: "×", ariaLabel: `Xóa ${name}`, onclick: () => removeRef(ref) }));
  }));
}

function insert(name) {
  const box = $("prompt");
  const before = box.value.slice(0, box.selectionStart);
  box.focus();
  box.setRangeText((before && !/\s$/.test(before) ? " " : "") + name + " ", box.selectionStart, box.selectionEnd, "end");
  changed();
}

function removeRef(ref) {
  const n = refs.indexOf(ref) + 1;
  if (!n) return;
  refs = refs.filter((r) => r !== ref);
  if (ref.preview) URL.revokeObjectURL(ref.preview);
  // các ảnh sau dồn số lên: sửa luôn tên trong prompt để không trỏ nhầm ảnh
  $("prompt").value = $("prompt").value.replace(/@Image(\d+)( ?)/g, (all, k, space) =>
    (+k === n ? "" : +k > n ? `@Image${k - 1}${space}` : all));
  renderRefs();
  changed();
}

async function addFiles(files) {
  const max = model()?.max_references ?? 0;
  const images = [...files].filter((f) => f.type.startsWith("image/"));
  if (!max || !images.length) return;
  if (images.length > max - refs.length) toast(`Model này nhận tối đa ${max} ảnh`);
  await Promise.all(images.slice(0, Math.max(0, max - refs.length)).map(async (file) => {
    const ref = { preview: URL.createObjectURL(file), loading: true };
    refs.push(ref);
    renderRefs();
    changed();
    const body = new FormData();
    body.append("file", file);
    try {
      Object.assign(ref, await api("/uploads", { method: "POST", body }), { loading: false });
    } catch (error) {
      removeRef(ref);
      toast(`${file.name}: ${error.message}`);
    }
    renderRefs();
    changed();
  }));
}

/** Vì sao chưa gửi được; "" = gửi được. */
function problem() {
  const m = model(), prompt = $("prompt").value;
  if (!m) return "Chưa chọn model";
  if (!m.active) return `${m.name} đang bảo trì, chọn model khác`;
  if (usedRefs().length > m.max_references && m.max_references) return `${m.name} nhận tối đa ${m.max_references} ảnh tham chiếu`;
  const wrong = [...prompt.matchAll(/@Image(\d+)/g)].find(([, k]) => +k < 1 || +k > usedRefs().length);
  if (wrong) return m.max_references ? `Prompt nhắc ${wrong[0]} nhưng chưa có ảnh này` : `Prompt nhắc ${wrong[0]} nhưng ${m.name} không nhận ảnh`;
  if (m.prompt_max_chars && prompt.length > m.prompt_max_chars) return `Prompt dài ${prompt.length} ký tự, ${m.name} nhận tối đa ${m.prompt_max_chars}`;
  if (price === null) return "Model không nhận kết hợp tùy chọn / ảnh tham chiếu này";
  return "";
}

function renderSubmit() {
  const text = problem();
  $("form-error").textContent = text;
  $("submit").disabled = !!text || sending || price === undefined || !$("prompt").value.trim() || usedRefs().some((r) => r.loading);
  $("submit").textContent = sending ? "Đang gửi…" : "Tạo video" + (price ? ` · ${price} credit` : "");
}

let quoted = "", quoteTimer;
function changed() {
  saveForm();
  const body = { model: $("model").value, output: output(), references: usedRefs().length };
  const key = JSON.stringify(body);
  if (body.model && key !== quoted) {
    quoted = key;
    price = undefined;
    clearTimeout(quoteTimer);
    quoteTimer = setTimeout(async () => {
      try {
        const { credits } = await api("/quote", { method: "POST", json: body });
        if (quoted !== key) return;
        price = credits;
        renderSubmit();
      } catch (error) {
        if (quoted !== key) return;
        quoted = "";          // lần đổi kế tiếp hỏi lại
        $("form-error").textContent = `Chưa hỏi được giá: ${error.message}`;
        quoteTimer = setTimeout(changed, 10000);
      }
    }, 250);
  }
  renderSubmit();
}

$("prompt").oninput = changed;
$("model").onchange = () => { renderOptions(); renderRefs(); changed(); };
$("files").onchange = (e) => { addFiles(e.target.files); e.target.value = ""; };
for (const type of ["dragover", "dragleave", "drop"]) {
  $("create").addEventListener(type, (e) => {
    if (!e.dataTransfer?.types.includes("Files")) return;
    e.preventDefault();
    $("drop").classList.toggle("over", type === "dragover");
    if (type === "drop") addFiles(e.dataTransfer.files);
  });
}
document.addEventListener("paste", (e) => {
  if (e.clipboardData?.files.length && !$("main").hidden) { e.preventDefault(); addFiles(e.clipboardData.files); }
});

$("create").onsubmit = async (e) => {
  e.preventDefault();
  if ($("submit").disabled) return;
  sending = true;
  renderSubmit();
  const body = { model: $("model").value, prompt: $("prompt").value.trim(), output: output(), references: usedRefs().map((r) => r.id) };
  // Lần trước mất kết nối giữa chừng mà nội dung y nguyên: gửi lại cùng mã, GenWay trả việc cũ, không trừ credit lần nữa
  const same = JSON.stringify(body), last = load(UNCONFIRMED);
  const request_id = last?.same === same ? last.request_id
    : "gv-" + Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
  localStorage.setItem(UNCONFIRMED, JSON.stringify({ same, request_id }));
  let failure = "";
  try {
    const job = await api("/jobs", { method: "POST", json: { ...body, request_id } });
    localStorage.removeItem(UNCONFIRMED);
    keep(job);
    renderJobs();
    refreshAccount();
    toast("Đã gửi, tiến độ hiện ở mục Đang tạo");
  } catch (error) {
    failure = error.message;
    if (error.uncertain) failure += ". Chưa rõ GenWay đã nhận chưa: bấm Tạo video lần nữa, không bị trừ credit hai lần.";
    else localStorage.removeItem(UNCONFIRMED);
  }
  sending = false;
  renderSubmit();
  if (failure) $("form-error").textContent = failure;
};

/** Đưa prompt, ảnh và tùy chọn của một video cũ vào form. */
function reuse(job) {
  if (models.some((m) => m.id === job.model)) $("model").value = job.model;
  $("prompt").value = job.prompt;
  choice = { ...choice, ...job.output };
  refs = job.references.map((r) => ({ ...r }));
  renderOptions();
  renderRefs();
  changed();
  $("create").scrollIntoView({ behavior: "smooth", block: "nearest" });
  $("prompt").focus({ preventScroll: true });
}

// ---- tiến độ + danh sách ----

const jobs = new Map();     // id → việc
const cards = new Map();    // id → {node, same}: chỉ vẽ lại thẻ khi dữ liệu đổi (video đang phát không bị ngắt)
let cursor = null, listed = false;

const isActive = (job) => job.status === "queued" || job.status === "running";

/** Ghi dữ liệu mới của một việc; câu trả lời về muộn không kéo việc đã xong về "đang tạo". */
function keep(job) {
  const old = jobs.get(job.id);
  if (!(old && !isActive(old) && isActive(job))) jobs.set(job.id, job);
}

const modelName = (id) => models.find((m) => m.id === id)?.name ?? id;

function elapsed(job) {
  const s = Math.max(0, Math.round((Date.now() - new Date(job.created_at)) / 1000));
  const two = (n) => String(n).padStart(2, "0");
  return s >= 3600 ? `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}` : `${Math.floor(s / 60)}:${two(s % 60)}`;
}

function details(job) {
  const { durationS, aspect, resolution } = job.output;
  const prompt = el("p", { className: "prompt", textContent: job.prompt, title: "Bấm để xem đủ" });
  prompt.onclick = () => prompt.classList.toggle("open");
  return [
    prompt,
    job.references.length ? el("div", { className: "thumbs" }, ...job.references.map((r, i) =>
      el("img", { src: r.url ?? "", alt: `@Image${i + 1}`, title: `@Image${i + 1}`, loading: "lazy" }))) : null,
    el("p", { className: "meta", textContent: [modelName(job.model), (job.video?.duration ?? durationS) && `${job.video?.duration ?? durationS} giây`,
      aspect, resolution, job.status !== "failed" && job.credits != null && `${job.credits} credit`,
      job.created_at && new Date(job.created_at).toLocaleString("vi", { dateStyle: "short", timeStyle: "short" })].filter(Boolean).join(" · ") }),
  ];
}

const reuseButton = (job) => el("button", { type: "button", textContent: "Dùng lại prompt", onclick: () => reuse(job) });

function activeCard(job) {
  const percent = Math.min(99, Math.round(job.progress));
  const text = job.status === "queued" ? "Đang chờ tới lượt" : percent ? `Đang tạo ${percent}%` : "Đang tạo";
  const fill = el("div");
  if (percent) fill.style.width = `${percent}%`;
  const bar = el("div", { className: "bar" + (percent ? "" : " waiting"), role: "progressbar", ariaLabel: "Tiến độ", ariaValueMin: "0", ariaValueMax: "100" }, fill);
  if (percent) bar.ariaValueNow = String(percent);
  const time = el("span", { className: "elapsed", textContent: elapsed(job), title: "Thời gian từ lúc gửi" });
  time.dataset.job = job.id;
  return el("article", { className: "panel job" }, el("div", { className: "info" },
    el("div", { className: "status" }, el("span", { textContent: text }), time), bar, ...details(job)));
}

function doneCard(job) {
  if (job.status !== "succeeded") {
    return el("article", { className: "panel job failed" }, el("p", { className: "problem", textContent: job.error ?? "Không tạo được" }),
      el("div", { className: "info" }, ...details(job), el("div", { className: "actions" }, reuseButton(job))));
  }
  const media = el("div", { className: "media" });
  const playable = job.video && !job.expired;
  if (playable) {
    const play = el("button", { type: "button", className: "play", textContent: "▶", ariaLabel: "Phát video" });
    play.onclick = () => media.replaceChildren(el("video", { src: job.video.url, controls: true, autoplay: true, playsInline: true }));
    media.append(...(job.video.poster ? [el("img", { src: job.video.poster, alt: "", loading: "lazy" })] : []), play);
  } else {
    media.append(el("span", { className: "gone", textContent: job.expired ? "GenWay đã xóa file (quá hạn lưu)" : "Không có file video" }));
  }
  return el("article", { className: "panel job" }, media, el("div", { className: "info" }, ...details(job),
    el("div", { className: "actions" }, playable ? el("a", { href: `/api/jobs/${job.id}/download`, textContent: "Tải về" }) : null, reuseButton(job))));
}

function place(container, list, make) {
  const nodes = list.map((job) => {
    const same = JSON.stringify(job);
    let card = cards.get(job.id);
    if (card?.same !== same) cards.set(job.id, card = { same, node: make(job) });
    return card.node;
  });
  for (const node of [...container.children]) if (!nodes.includes(node)) node.remove();
  nodes.forEach((node, i) => { if (container.children[i] !== node) container.insertBefore(node, container.children[i] ?? null); });
}

function renderJobs() {
  const all = [...jobs.values()].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));
  const active = all.filter(isActive), done = all.filter((j) => !isActive(j));
  $("active-section").hidden = !active.length;
  $("active-count").textContent = active.length;
  place($("active"), active, activeCard);
  place($("done"), done, doneCard);
  $("empty").hidden = !listed || !!all.length;
  $("more").hidden = !cursor;
  document.title = (active.length ? `(${active.length}) ` : "") + "GenWay Video";
}

async function loadJobs(next = null) {
  try {
    const page = await api("/jobs?limit=48" + (next ? `&cursor=${encodeURIComponent(next)}` : ""));
    page.jobs.forEach(keep);
    if (next || !listed) cursor = page.cursor;   // làm mới trang đầu thì giữ nguyên chỗ đang xem tới
    listed = true;
    $("list-error").textContent = "";
  } catch (error) {
    $("list-error").textContent = `Chưa tải được danh sách: ${error.message}`;
  }
  renderJobs();
}

$("more").onclick = async () => {
  $("more").disabled = true;
  await loadJobs(cursor);
  $("more").disabled = false;
};

async function pollActive() {
  const active = [...jobs.values()].filter(isActive);
  if (active.length) {
    const results = await Promise.allSettled(active.map((job) => api(`/jobs/${job.id}`)));
    const fresh = results.filter((r) => r.status === "fulfilled").map((r) => r.value);
    fresh.forEach(keep);
    renderJobs();
    const ended = fresh.filter((j) => !isActive(j));
    if (ended.length) {
      refreshAccount();
      const ok = ended.filter((j) => j.status === "succeeded").length;
      toast([ok && `${ok} video đã xong`, ended.length - ok && `${ended.length - ok} video lỗi`].filter(Boolean).join(", "));
    }
  }
  setTimeout(pollActive, POLL_ACTIVE);
}

// ---- mở trang ----

async function start() {
  try {
    const [account, list] = await Promise.all([api("/account"), api("/models")]);
    showAccount(account);
    models = list;
  } catch (error) {
    if (!["no_key", "invalid_api_key"].includes(error.code)) {
      toast(error.message);
      setTimeout(start, 5000);
    }
    return;
  }
  const saved = load(FORM) ?? {};
  $("model").replaceChildren(...models.map((m) => el("option", { value: m.id, textContent: m.name + (m.active ? "" : " (bảo trì)") })));
  $("model").value = [saved.model, "muse-video", models[0]?.id].find((id) => models.some((m) => m.id === id)) ?? "";
  $("prompt").value = saved.prompt ?? "";
  choice = saved.choice ?? {};
  refs = saved.refs ?? [];
  started = true;
  $("main").hidden = false;
  renderOptions();
  renderRefs();
  changed();
  await loadJobs();
  setTimeout(pollActive, POLL_ACTIVE);
  setInterval(() => { if (!document.hidden) loadJobs(); }, POLL_LIST);
  setInterval(() => document.querySelectorAll(".elapsed").forEach((n) => {
    const job = jobs.get(n.dataset.job);
    if (job) n.textContent = elapsed(job);
  }), 1000);
}
start();
