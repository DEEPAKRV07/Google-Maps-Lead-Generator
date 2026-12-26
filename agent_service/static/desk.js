const $ = selector => document.querySelector(selector);
let token = "", leads = [], view = "all", mode, generation = 0;
async function loadBrand() {
  try {
    const result = await fetch("/brand", {cache: "no-store", redirect: "error"});
    if (!result.ok) return;
    const brand = await result.json();
    document.title = brand.app_title;
    $("#company").textContent = brand.company_name;
    $("#shortName").textContent = brand.short_name;
    $("#tagline").textContent = brand.tagline;
    if (/^#[0-9a-f]{6}$/i.test(brand.accent_color)) {
      const color = brand.accent_color;
      document.documentElement.style.setProperty("--accent", color);
      $("meta[name=theme-color]").content = color;
      const [r, g, b] = color.slice(1).match(/../g).map(x => parseInt(x, 16));
      const ink = 299*r + 587*g + 114*b > 150000 ? "#132c31" : "#fff";
      document.documentElement.style.setProperty("--on-accent", ink);
    }
  } catch {} // The static sign-in page also works when branding is unavailable.
}
loadBrand();

function clearSession() {
  token = "";
  leads = [];
  mode = null;
  generation++;
  $("#token").value = "";
  $("#preview").close();
  $("#apiHealth").textContent = $("#nextRun").textContent = "";
  $("#confirm").onclick = null;
  document.querySelectorAll("#preview .recipient,#preview .subject,#preview pre,#cards,#counts,#modes,#notice")
    .forEach(node => node.replaceChildren());
  $("#desk").hidden = $("#lock").hidden = true;
  $("#login").hidden = false;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options, cache: "no-store", redirect: "error",
    headers: {"X-Team-Token": token, "Content-Type": "application/json"}
  });
  if (response.status === 401 || response.status === 503) {
    clearSession();
    $("#token").focus();
    throw Error(response.status === 401
      ? "Check your shared team token and sign in again."
      : "Team access is unavailable. Ask the team administrator to check access.");
  }
  if (!response.ok) throw Error("Request failed (" + response.status + "). Please retry.");
  return response.json();
}
function showSandbox(health) {
  $("#sandbox").hidden = !health.test_mode;
}
fetch("/health", {cache: "no-store"}).then(r => r.json()).then(showSandbox).catch(() => {});
function showStatus(health) {
  showSandbox(health);
  const email = {gmail_smtp: "Gmail", resend: "Resend", mailpit: "Mailpit"}[mode.email_provider];
  const whatsapp = {simulator: "Simulator (No Account)", draft: "Draft-Only (wa.me)", cloud_api: "Cloud API"};

  $("#apiHealth").textContent = health.status === "ok" && health.db_exists ? "API and database online" : "Check database";
  const flags = [
    "Telegram Alerts: " + mode.telegram,
    "Email: " + (email || "Draft-Only") +
      (mode.email_sandbox_fallback && email && email !== "Mailpit" ? " + Mailpit Fallback" : ""),
    "WhatsApp: " + (whatsapp[mode.whatsapp_mode] || whatsapp.draft),
    "Auto-Email: " + (mode.auto_email ? "ON" : "OFF (Draft-Only)"),
    "Auto-WhatsApp: " + (mode.auto_whatsapp ? "ON" : "OFF (wa.me)"),
    "Daily Email Quota: " + mode.email_quota.used + "/" + mode.email_quota.limit
  ];
  $("#modes").replaceChildren(...flags.map(text => {
    const item = document.createElement("span");
    item.textContent = text;
    return item;
  }));
  const labels = {pending: "Pending", high_fit: "High-Fit", emailed: "Emailed", needs_handoff: "Needs Handoff"};
  $("#counts").replaceChildren(...Object.entries(labels).map(([key, label]) => {
    const item = document.createElement("div"), count = document.createElement("strong");
    count.textContent = mode.funnel[key];
    item.append(count, label);
    return item;
  }));
  $("#nextRun").textContent = mode.next_run
    ? "Next run around " + new Date(mode.next_run).toLocaleTimeString() + " · Based on the last filter check-in"
    : "No recent filter check-in. Check the n8n schedule.";
}
async function review(lead) {
  const dialog = $("#preview");
  try {
    const request = generation;
    const email = await api("/outreach/email-preview/" + lead.lead_id);
    if (!token || request !== generation) return;
    dialog.querySelector(".recipient").textContent = "To " + email.to;
    dialog.querySelector(".subject").textContent = email.subject;
    dialog.querySelector("pre").textContent = email.body;
    $("#confirm").disabled = !email.body;
    $("#cancel").onclick = () => dialog.close();
    $("#confirm").onclick = async () => {
      $("#confirm").disabled = true;
      dialog.close();
      try {
        const result = await api("/outreach/send-email", {
          method: "POST", body: JSON.stringify({lead_id: lead.lead_id, approved_by_team: true, preview_id: email.preview_id})
        });
        await load();
        $("#notice").textContent = "Email · " + result.status.replaceAll("_", " ").toLowerCase();
      } catch (e) { $("#notice").textContent = e.message; }
    };
    dialog.showModal();
  } catch (e) { $("#notice").textContent = e.message; }
}
function render() {
  const cards = $("#cards");
  cards.replaceChildren();
  for (const lead of leads) {
    const handoff = lead.conversation_state === "NEEDS_HUMAN_HANDOFF";
    if (view === "handoff" && !handoff || view === "approved" && lead.feedback !== "APPROVED") continue;
    const card = $("#card").content.firstElementChild.cloneNode(true);
    const field = key => card.querySelector(key);
    field("h2").textContent = lead.name;
    field(".source").textContent = lead.source.replaceAll("_", " ");
    field(".score").textContent = "Priority " + lead.priority_score;
    field(".state").textContent = [lead.conversation_state, lead.feedback].filter(Boolean).join(" · ").replaceAll("_"," ").toLowerCase();
    if (handoff) field(".state").classList.add("urgent");
    field(".contact").textContent = [lead.phone, lead.email].filter(Boolean).join(" · ");
    field(".message").textContent = lead.message;
    field(".gaps").textContent = lead.what_they_lack || "Needs review";
    field("blockquote").textContent = lead.pitch_statement || "Review the conversation before replying.";
    field(".copy").disabled = !lead.pitch_statement;
    field(".copy").onclick = async event => {
      try {
        await navigator.clipboard.writeText(lead.pitch_statement);
        event.target.textContent = "Copied";
      } catch { $("#notice").textContent = "Select the pitch text to copy it manually."; }
    };
    const reason = lead.email_sent_at ? "Already emailed" :
      lead.email_opt_out || lead.conversation_state !== "OUTREACH_PENDING" ? "Outreach paused" :
      !mode.email_provider ? "Draft-Only — add Gmail App Password" :
      !lead.email ? "No email address" :
      lead.test_blocked ? "Sandbox: outside test email allowlist" :
      lead.outreach_status === "SENT_SANDBOX_FALLBACK" ? "Mailpit capture only. Check primary delivery." :
      mode.email_quota.used >= mode.email_quota.limit ? "Daily quota reached" :
      ["FAILED", "SENDING"].includes(lead.outreach_status) ? "Check delivery before retrying" : "";
    field(".availability").textContent = reason;
    field(".send").disabled = Boolean(reason);
    field(".send").onclick = () => review(lead);
    field("textarea").value = lead.feedback_notes || "";
    if (lead.whatsapp_url) field("a").href = lead.whatsapp_url;
    else field("a").hidden = true;
    field(".actions").onclick = async event => {
      const decision = event.target.dataset.action;
      if (!decision) return;
      const controls = card.querySelectorAll("button");
      const disabled = Array.from(controls, b => b.disabled);
      controls.forEach(b => b.disabled = true);
      try {
        await api("/leads/" + lead.lead_id + "/feedback", {
          method: "POST", body: JSON.stringify({decision, notes: field("textarea").value})
        });
        await load();
      } catch (e) { $("#notice").textContent = e.message; }
      finally { controls.forEach((b, i) => b.disabled = disabled[i]); }
    };
    cards.append(card);
  }
  if (!cards.childElementCount) cards.textContent = "No matching leads in this batch.";
}
async function load(append = false) {
  $("#notice").textContent = "";
  try {
    const request = ++generation;
    const [result, status, health] = await Promise.all([
      api("/leads/team?offset=" + (append ? leads.length : 0)), api("/automation/status"), api("/health")
    ]);
    if (!token || request !== generation) return;
    mode = status;
    showStatus(health);
    leads = append ? leads.concat(result.leads) : result.leads;
    $("#more").hidden = result.leads.length < 50;
    $("#login").hidden = true;
    $("#desk").hidden = $("#lock").hidden = false;
    render();
  } catch (e) { $("#notice").textContent = e.message; }
}
$("#login").onsubmit = event => {
  event.preventDefault();
  token = $("#token").value.trim();
  $("#token").value = "";
  if (!token) {
    $("#notice").textContent = "Enter your shared team token.";
    $("#token").focus();
    return;
  }
  load();
};
$("#lock").onclick = () => { clearSession(); location.reload(); };
window.addEventListener("pagehide", clearSession);
$("#refresh").onclick = () => load();
$("#more").onclick = () => load(true);
document.querySelectorAll("[data-view]").forEach(button => button.onclick = () => {
  view = button.dataset.view;
  document.querySelectorAll("[data-view]").forEach(b => b.setAttribute("aria-pressed", String(b === button)));
  render();
});
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js");
