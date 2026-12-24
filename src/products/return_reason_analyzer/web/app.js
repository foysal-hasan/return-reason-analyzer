import { $, action, api as call, busy, el, say, showUser } from "/static/common.js";

const api = (path, ...rest) => call("/return-reason-analyzer" + path, ...rest);
const PAGE = 50, POLL_MS = 1500;
const FOUND_BY = { both: "same words and meaning", words: "same words", meaning: "similar meaning" };
let causes = [], current = null, chosen = null, sku = null, notes = [], timer = 0;

const pause = () => new Promise((done) => setTimeout(done, POLL_MS));
const money = (value) => Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const percent = (share) => `${Math.round(share * 100)}%`;
const list = (items) => el("ul", {}, ...items.map((textContent) => el("li", { textContent })));
const failed = (what, error) => error && el("p", { className: "note", textContent: `${what}: ${error}` });

// Adding and listing
$("upload").onsubmit = (e) => {
  e.preventDefault();
  const form = e.target, data = new FormData(form);
  if (!data.get("name").trim()) data.set("name", data.get("returns").name.slice(0, 120));
  if (!data.get("sales").size) data.delete("sales");
  busy(e.submitter, "Uploading…", async () => { const { id } = await api("/datasets", "POST", data); form.reset(); location.hash = `#set/${id}`; });
};
$("sample").onclick = (e) => busy(e.target, "Adding…", async () => { location.hash = `#set/${(await api("/datasets/sample", "POST")).id}`; });
let oldest = null;
async function loadSets(older = false) {
  const page = await api(`/datasets?limit=${PAGE}` + (older === true ? `&before=${oldest}` : ""));
  oldest = page.at(-1)?.id ?? oldest;
  $("older").hidden = page.length < PAGE;
  if (older !== true) $("set-list").replaceChildren();
  $("set-list").append(...page.map((d) => el("tr", {}, el("td", {}, el("a", { href: `#set/${d.id}`, textContent: d.name })), el("td", { textContent: d.return_count.toLocaleString() }), el("td", { textContent: `${new Date(d.created_at).toLocaleString()} by ${d.created_by}` }))));
  if (older !== true && !page.length) $("set-list").append(el("tr", {}, el("td", { colSpan: 3 }, "No reports yet. ", el("a", { href: "#new", textContent: "Add your returns." }))));
}
$("older").onclick = (e) => busy(e.target, "Loading…", () => loadSets(true));
$("delete").onclick = (e) => { if (confirm(`Delete “${current.name}” and all its labels?`)) busy(e.target, "Deleting…", async () => { await api(`/datasets/${current.id}`, "DELETE"); location.hash = "#sets"; }); };

// One report. Reports, labels and briefs are made in the background, so look again until they are done.
async function openSet(id) {
  $("report").hidden = true; $("title").textContent = ""; $("notice").hidden = true;
  chosen = sku = null; notes = []; $("found").replaceChildren(); $("search").reset();
  if (!causes.length) causes = await api("/causes");
  await show(await api(`/datasets/${id}`));
}
const working = (d) => d.status === "working" || d.labelling || d.briefing;
async function show(fresh) {
  const relabelled = current?.id === fresh.id && current.labelling && !fresh.labelling;
  current = fresh;
  render(); follow();
  if (relabelled) return choose(chosen, sku, false); // The notes on the page still show the causes from before.
  if (fresh.report && !chosen && fresh.report.causes.length) await choose(fresh.report.causes[0].id, null, false);
}
function follow() {
  clearTimeout(timer);
  if (!current || !working(current)) return;
  const id = current.id;
  timer = setTimeout(async () => {
    try { const fresh = await api(`/datasets/${id}`); if (current?.id === id) await show(fresh); }
    catch (e) { if (current?.id === id) { say(e.message, true); follow(); } }
  }, POLL_MS);
}
function render() {
  const d = current, r = d.report;
  $("title").textContent = d.name;
  const text = d.error ?? (d.status === "working" ? (r ? "Working out the figures again…" : `Reading ${d.return_count.toLocaleString()} returns…`) : "");
  $("notice").hidden = !text; $("notice").textContent = text;
  $("report").hidden = !r;
  if (!r) return;
  $("headline").textContent = `${money(r.loss)} lost on ${r.returns.toLocaleString()} returns`;
  $("subline").textContent = (r.first_date ? `${r.first_date} to ${r.last_date}. ` : "") + `Refunds of ${money(r.refunds)} are returned revenue, so they are not counted as loss.` + (r.incomplete_costs ? ` ${r.incomplete_costs.toLocaleString()} returns lack some costs, so the true loss is higher.` : "");
  const most = Math.max(...r.causes.map((c) => Number(c.cost)), 0.01);
  $("causes").replaceChildren(...r.causes.map((c) => {
    const pick = action(c.label, () => choose(c.id));
    pick.setAttribute("aria-pressed", c.id === chosen);
    return el("tr", { className: c.id === chosen ? "on" : "" }, el("td", {}, pick), el("td", {}, `${money(c.cost)}, ${percent(c.share)} `, el("meter", { value: Number(c.cost), max: most, ariaLabel: `${c.label}: share of the largest loss` })), el("td", { textContent: c.count.toLocaleString() }));
  }));
  $("hotspots").replaceChildren(...r.hotspots.map((h) => el("li", {}, action(`${h.product}: ${h.label.toLowerCase()}`, () => choose(h.cause, h.sku), "product"),
    el("div", { textContent: `${h.count} of ${h.of} returns, compared with ${percent(h.elsewhere)} for other products. Loss ${money(h.cost)}.${h.return_rate === null ? "" : ` Return rate ${(h.return_rate * 100).toFixed(1)}%.`}` }))));
  if (!r.hotspots.length) $("hotspots").append(el("li", { textContent: "No product stands out." }));
  renderBrief(); renderCause();
}
function renderBrief() {
  const d = current, b = d.brief;
  const ask = action(d.briefing ? "Writing…" : b ? "Write it again with AI" : "Write a brief with AI", (e) => busy(e.target, "Starting…", async () => show(await api(`/datasets/${d.id}/brief`, "POST"))));
  ask.disabled = d.briefing;
  $("brief").replaceChildren(...[el("p", { className: "soft", textContent: "The figures are sent to Anthropic. Sentences with numbers that are not in your data are removed. Read the rest before you act on it." }), failed("No new brief", d.brief_error),
    b && d.brief_outdated && el("p", { className: "note", textContent: "The figures have changed since this was written." }), b && el("p", { textContent: b.sentences.join(" ") || "No sentence passed the number check." }),
    ...(b?.removed ?? []).map((r) => el("p", { className: "removed", textContent: `Removed: “${r.text}” ${r.why}` })), ask].filter(Boolean));
}

// One cause and its notes
async function choose(id, product = null, focus = true) {
  chosen = id; sku = product; notes = [];
  $("notes").replaceChildren(); render();
  try { await moreNotes(); } catch (e) { say(e.message, true); }
  if (focus) { $("detail").focus({ preventScroll: true }); if (innerWidth <= 900) $("detail").scrollIntoView(); }
}
function renderCause() {
  const c = current.report.causes.find((x) => x.id === chosen);
  if (!c) return $("cause").replaceChildren(chosen ? el("h2", { textContent: "No returns have this cause any more" }) : "");
  const out = el("output"), slider = el("input", { type: "range", min: 0, max: 100, step: 5, value: $("cut")?.value ?? 25, id: "cut" });
  slider.oninput = () => { out.textContent = `Preventing ${slider.value}% of these returns would have avoided ${money((c.cost * slider.value) / 100)} in this period.`; };
  slider.oninput();
  $("cause").replaceChildren(...[el("h2", { textContent: c.label }), el("p", { textContent: `${c.count.toLocaleString()} returns, ${money(c.average)} lost on average.${c.owner ? ` Usually fixed by: ${c.owner.toLowerCase()}.` : ""}` }),
    ...(c.id === "unclassified" ? labelling() : []),
    el("h3", { textContent: "What to do" }), list(c.fixes), el("div", { className: "slider" }, el("label", { htmlFor: "cut", textContent: "What if you prevented some of them?" }), slider, out),
    el("h3", { textContent: "Costliest products" }), list(c.top_products.map((p) => `${p.product}: ${money(p.cost)}`)),
    c.themes.length && el("h3", { textContent: "Similar notes" }), c.themes.length && list(c.themes.map((t) => `${t.count} like “${t.example}”`))].filter(Boolean));
}
function labelling() {
  const d = current;
  const ask = action(d.labelling ? "Reading the notes…" : "Label these with AI", (e) => busy(e.target, "Starting…", async () => show(await api(`/datasets/${d.id}/labels`, "POST"))), "main");
  ask.disabled = d.labelling || !d.unread_notes;
  return [ask, el("p", { className: "soft", textContent: d.unread_notes ? `${d.unread_notes.toLocaleString()} notes the AI has not read. Up to 60 are sent to Anthropic at a time.` : "The AI has read every unclear note, or there are none with text." }), failed("Not labelled", d.label_error),
    d.labelled !== null && !d.labelling && el("p", { textContent: `The AI labelled ${d.labelled} notes the last time.` }), d.label_problems.length && el("details", {}, el("summary", { textContent: `${d.label_problems.length} AI labels failed the checks` }), list(d.label_problems))].filter(Boolean);
}
async function moreNotes() {
  const wanted = `${chosen} ${sku}`, query = new URLSearchParams({ cause: chosen, limit: PAGE });
  if (sku) query.set("sku", sku);
  if (notes.length) query.set("after", notes.at(-1).id);
  const page = await api(`/datasets/${current.id}/returns?${query}`);
  if (wanted !== `${chosen} ${sku}`) return;
  notes.push(...page);
  $("notes-title").textContent = sku ? `Notes about ${notes[0]?.product ?? sku}` : "Notes";
  $("notes").append(...page.map((r) => note(r, true)));
  $("more-notes").hidden = page.length < PAGE;
}
$("more-notes").onclick = (e) => busy(e.target, "Loading…", moreNotes);
function note(r, editable = false, extra = "") {
  const by = () => ({ rules: "labelled by rules", ai: "labelled by AI", person: `labelled by ${r.labelled_by}` })[r.source];
  const about = el("small"), describe = () => { about.textContent = `${r.return_id}, ${r.product}, loss ${money(r.loss)}${r.cost_complete ? "" : " or more"}, ${by()}${extra}`; };
  describe();
  if (!editable) return el("div", { className: "item" }, el("p", { textContent: r.reason || "(no note)" }), about);
  const select = el("select", { ariaLabel: `Cause of ${r.return_id}` }, ...causes.map((c) => el("option", { value: c.id, textContent: c.label })));
  select.value = r.cause;
  select.onchange = () => busy(select, "Saving…", async () => {
    try { Object.assign(r, await api(`/returns/${r.id}`, "PATCH", { expected: r.cause, cause: select.value })); }
    catch (e) { select.value = r.cause; throw e; }
    describe(); await show(await api(`/datasets/${current.id}`));
    return "Saved.";
  });
  return el("div", { className: "item" }, el("p", { textContent: r.reason || "(no note)" }), about, el("div", {}, select));
}

$("search").onsubmit = (e) => {
  e.preventDefault();
  const id = current.id, query = new FormData(e.target).get("query");
  busy(e.submitter, "Searching…", async () => {
    let found = await api(`/datasets/${id}/searches`, "POST", { query });
    while (found.status === "working") { await pause(); if (current?.id !== id) return; found = await api(`/searches/${found.id}`); }
    if (current?.id !== id) return;
    $("found").replaceChildren(...(found.notice ? [el("p", { className: "note", textContent: found.notice })] : []), ...found.results.map((r) => note(r, false, `, ${FOUND_BY[r.found_by]}`)), ...(found.results.length || found.status === "failed" ? [] : [el("p", { textContent: "No note matches." })]));
  });
};

const VIEWS = { new: () => {}, sets: loadSets, set: openSet };
async function route() {
  const [name, id] = location.hash.slice(1).split("/"), view = VIEWS[name] && (name !== "set" || id) ? name : "new";
  clearTimeout(timer); current = null;
  for (const v of Object.keys(VIEWS)) $(`${v}-view`).hidden = v !== view;
  document.querySelectorAll("nav a").forEach((a) => (a.hash === `#${view === "set" ? "sets" : view}` ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  say("Loading…");
  try { await VIEWS[view](id); say(""); } catch (e) { say(e.message, true); }
}
addEventListener("hashchange", route);
showUser().then(route, (e) => say(e.message, true));
