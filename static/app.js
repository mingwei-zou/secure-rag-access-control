"use strict";

// Keep the bearer credential and every returned excerpt in this tab only.
(() => {
  const byId = id => document.getElementById(id);
  const value = id => byId(id).value;
  const labels = { search: "Search", grants: "Grants", audit: "Audit" };
  const titles = { search: "Knowledge search", grants: "Document access", audit: "Security audit" };
  let session = null;
  let revision = 0;
  let control = new AbortController();
  let resultEnd = null;
  let nextGrantEnd = null;
  let clockOffset = 0;
  const now = () => Math.floor((Date.now() + clockOffset) / 1000);
  const timestamp = seconds => new Date(seconds * 1000).toISOString().slice(0, 19).replace("T", " ");
  const clock = seconds => timestamp(seconds).slice(11) + " UTC";

  function node(tag, text, cls) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  }

  function notice(text = "", error = false) {
    const message = byId("notice");
    message.textContent = text;
    message.className = error ? "error" : "";
    message.hidden = !text;
  }

  function empty(title, body) {
    const box = node("div", undefined, "empty");
    box.append(node("b", title), node("span", body));
    return box;
  }

  function resetViews() {
    // Discard requests from the previous user or tab even if their fetch resolves late.
    revision++;
    control.abort();
    control = new AbortController();
    for (const name of Object.keys(labels)) byId(name + "-view").hidden = true;
    for (const id of ["response", "alerts", "events", "active-grants", "document", "employee", "last-check"]) {
      byId(id).replaceChildren();
    }
    resultEnd = nextGrantEnd = null;
    notice();
  }

  function endSession(message = "") {
    session = null;
    resetViews();
    byId("tabs").replaceChildren();
    byId("identity").textContent = "";
    byId("session-end").textContent = "";
    byId("console").hidden = byId("logout").hidden = true;
    byId("welcome").hidden = false;
    for (const form of document.forms) form.reset();
    byId("password").value = "";
    notice(message, Boolean(message));
    if (message) byId("password").focus();
  }

  function checkExpiry() {
    if (!session) return;
    const t = now();
    if (t >= session.expires_at) {
      endSession("Session expired. Sign in again.");
    } else if (resultEnd && t >= resultEnd) {
      resultEnd = null;
      byId("response").replaceChildren(empty("Temporary access expired", "Search again to see the currently available sources."));
    } else if (nextGrantEnd && t >= nextGrantEnd) {
      nextGrantEnd = null;
      byId("active-grants").replaceChildren(empty("The access window changed", "Refresh to check current grants."));
    }
  }
  setInterval(checkExpiry, 500);
  document.addEventListener("visibilitychange", checkExpiry);
  window.addEventListener("pageshow", checkExpiry);
  window.addEventListener("pagehide", () => endSession());

  async function api(path, data) {
    const headers = {};
    if (session) headers.Authorization = "Bearer " + session.token;
    if (data) headers["Content-Type"] = "application/json";
    const started = Date.now();
    const epoch = revision;
    const res = await fetch("/api/" + path, {
      method: data ? "POST" : "GET",
      headers,
      body: data ? JSON.stringify(data) : undefined,
      signal: control.signal,
      cache: "no-store",
      credentials: "omit",
      redirect: "error"
    });
    if (revision !== epoch) throw new Error("View changed.");
    const date = Date.parse(res.headers.get("Date"));
    // Assume an HTTP date may have rounded down to the previous whole second.
    if (Number.isFinite(date)) clockOffset = date + 999 - started;
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      if (revision === epoch && session && res.status === 401) endSession("Session closed. Sign in again.");
      throw new Error(typeof body.detail === "string" ? body.detail : "Request failed (" + res.status + ").");
    }
    if (path === "audit/export") return res.blob();
    return res.status === 204 ? null : res.json();
  }

  // A newly mounted view invalidates all writes from earlier work, including errors.
  async function run(button, operation) {
    const epoch = revision;
    if (button.disabled) return;
    notice();
    const lock = button === byId("refresh-grants")
      ? document.querySelectorAll("#grants-view button")
      : button === byId("search").querySelector("[type=submit]")
        ? document.querySelectorAll("#search button") : [button];
    for (const el of lock) el.disabled = true;
    button.setAttribute("aria-busy", "true");
    try {
      const apply = await operation();
      checkExpiry();
      if (epoch === revision && apply) apply();
    } catch (error) {
      if (epoch === revision) notice(error.message || "Unable to contact the server.", true);
    } finally {
      button.removeAttribute("aria-busy");
      for (const el of lock) el.disabled = false;
    }
  }

  function openView(name) {
    resetViews();
    for (const item of byId("tabs").children) {
      if (item.dataset.view === name) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    }
    byId("page-title").textContent = titles[name];
    byId(name + "-view").hidden = false;
    byId("page-title").focus();
    if (name === "audit") refreshAudit();
    if (name === "grants") refreshGrants();
    if (name === "search") {
      byId("response").append(empty(
        "Try the Orion search",
        "Search as alex, change the temporary grant as robin in another tab, then repeat the search here. Each request checks access again."
      ));
    }
  }

  function startSession(data) {
    session = data;
    if (now() >= data.expires_at) return endSession("Session expired. Sign in again.");
    byId("welcome").hidden = true;
    byId("console").hidden = byId("logout").hidden = false;
    byId("identity").textContent = [data.username, ...data.roles].join(" / ");
    byId("session-end").textContent = "Session ends " + clock(data.expires_at);
    const views = [];
    if (data.roles.includes("staff")) views.push("search");
    if (data.roles.includes("admin")) views.push("grants");
    if (data.roles.includes("analyst")) views.push("audit");
    if (!views.length) views.push("search");
    for (const name of views) {
      const button = node("button", labels[name]);
      button.dataset.view = name;
      button.addEventListener("click", () => {
        if (byId(name + "-view").hidden) openView(name);
      });
      byId("tabs").append(button);
    }
    openView(views[0]);
  }

  byId("login").addEventListener("submit", event => {
    event.preventDefault();
    run(byId("login").querySelector("button"), async () => {
      const credentials = { username: value("username"), password: value("password") };
      byId("password").value = "";
      const data = await api("login", credentials);
      return () => startSession(data);
    });
  });
  byId("logout").addEventListener("click", () => {
    const token = session?.token;
    endSession();
    if (!token) return;
    const epoch = revision;
    // Clear local state immediately, even if revocation cannot reach the server.
    fetch("/api/logout", {
      method: "POST",
      headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: "{}", credentials: "omit", redirect: "error", keepalive: true
    }).then(res => {
      if (!res.ok) throw new Error();
    }).catch(() => {
      if (revision === epoch) notice("Signed out locally. Server revocation was not confirmed.", true);
    });
  });

  function showResult(data, query) {
    const panel = byId("response");
    resultEnd = data.valid_until;
    if (resultEnd && now() >= resultEnd) return checkExpiry();
    const meta = node("div", undefined, "meta");
    meta.append(node("span", "Request #" + data.request_id), node("span", data.engine),
                node("span", "“" + query + "”"));
    if (resultEnd) meta.append(node("span", "Display until " + clock(resultEnd)));
    panel.append(meta);
    if (!data.results.length) {
      panel.append(empty("No accessible matches", "Try a different query or switch ranking methods."));
      return;
    }
    const grid = node("div", undefined, "answer-grid");
    const answer = node("section", undefined, "card answer");
    answer.append(node("h2", "Cited answer", "label"));
    if (!data.answers.length) answer.append(node("p", "No answer selected from these sources."));
    for (const part of data.answers) {
      const p = node("p", part.text);
      p.append(node("span", part.citation, "tag"));
      answer.append(p);
    }
    const sources = node("section", undefined, "card");
    sources.append(node("h2", "Retrieved sources · " + data.results.length));
    for (const result of data.results) {
      const entry = node("article", undefined, "source");
      const title = node("h3");
      title.append(node("span", result.citation, "tag"), document.createTextNode(result.title));
      entry.append(title, node("p", result.excerpt));
      sources.append(entry);
    }
    grid.append(answer, sources);
    panel.append(grid);
  }

  byId("search").addEventListener("submit", event => {
    event.preventDefault();
    const query = value("query").trim();
    run(byId("search").querySelector("[type=submit]"), async () => {
      resultEnd = null;
      byId("response").replaceChildren();
      if (!query) throw new Error("Enter one or more search terms.");
      const data = await api("search", { query, k: Number(value("limit")), mode: value("mode") });
      return () => showResult(data, query);
    });
  });
  for (const chip of document.querySelectorAll(".chip")) {
    chip.addEventListener("click", () => {
      byId("query").value = chip.textContent;
      byId("search").requestSubmit();
    });
  }

  function table(headers, rows) {
    const scroller = node("div", undefined, "scroll");
    scroller.tabIndex = 0;
    const el = node("table");
    const head = el.createTHead().insertRow();
    for (const title of headers) head.append(node("th", title));
    const body = el.createTBody();
    for (const cells of rows) {
      const tr = body.insertRow();
      for (const item of cells) tr.insertCell().append(item ?? "—");
    }
    scroller.append(el);
    return scroller;
  }

  function showGrants(data) {
    const employee = value("employee") || "alex";
    const doc = value("document") || "SEC-07";
    byId("employee").replaceChildren(...data.users.map(u => new Option(u, u, false, u === employee)));
    byId("document").replaceChildren(...data.documents.map(d =>
      new Option(d.doc_id + " · " + d.title, d.doc_id, false, d.doc_id === doc)));
    const active = data.grants.filter(g => g.ends > now() && g.starts <= now());
    nextGrantEnd = active.length ? Math.min(...active.map(g => g.ends)) : null;
    const rows = active.map(g => {
      const button = node("button", "Revoke", "secondary");
      button.setAttribute("aria-label", "Revoke " + g.doc_id + " for " + g.user_id);
      button.addEventListener("click", () => changeGrant(g.user_id, g.doc_id, 0));
      return [g.user_id, node("code", g.doc_id), node("time", timestamp(g.starts)),
              node("time", timestamp(g.ends)), button];
    });
    byId("active-grants").replaceChildren(rows.length
      ? table(["Employee", "Document", "Start (UTC)", "End (UTC)", "Action"], rows)
      : empty("No active grants", "Use the form to start a new access window."));
  }

  function refreshGrants() {
    run(byId("refresh-grants"), async () => {
      const data = await api("grants");
      return () => showGrants(data);
    });
  }

  function changeGrant(user_id, doc_id, ttl_seconds) {
    run(byId("refresh-grants"), async () => {
      await api("grants", { user_id, doc_id, ttl_seconds });
      const message = (ttl_seconds ? "Granted " : "Revoked ") + doc_id + " for " + user_id + ".";
      const data = await api("grants").catch(() => null);
      return () => {
        if (data) showGrants(data);
        else byId("active-grants").replaceChildren();
        notice(message + (data ? "" : " Refresh to reload the list."), !data);
      };
    });
  }

  byId("refresh-grants").addEventListener("click", refreshGrants);
  byId("grants").addEventListener("submit", event => {
    event.preventDefault();
    changeGrant(value("employee"), value("document"), Number(value("duration")));
  });

  function explainEvent(event) {
    const details = event.details || {};
    if (["grant", "revoke"].includes(event.action) && details.doc_id) {
      const ttl = details.ttl_seconds ? " · " + details.ttl_seconds + "s" : "";
      return details.user_id + " / " + details.doc_id + ttl;
    }
    if (event.action === "search" && Array.isArray(details.hits)) {
      return details.hits.map(hit => hit.doc_id + " · " + hit.basis).join(", ") || "No matches";
    }
    return "View details";
  }

  function showAudit(data) {
    const alerts = byId("alerts");
    alerts.replaceChildren();
    if (!data.alerts.length) alerts.append(empty("No current alerts", "Review recent activity below."));
    for (const alert of data.alerts) {
      alerts.append(node("div", [alert.actor, alert.rule, "Count " + alert.count].join(" · "), "warning"));
    }
    const rows = data.events.map(event => {
      const details = node("details");
      details.append(node("summary", explainEvent(event)), node("pre", JSON.stringify(event.details, null, 2)));
      return [event.event_id, node("time", timestamp(event.ts)), event.actor, event.action,
              event.outcome, event.request_id, details];
    });
    byId("events").replaceChildren(rows.length
      ? table(["ID", "Time (UTC)", "Actor", "Action", "Outcome", "Request", "Evidence"], rows)
      : empty("No recent events", "Refresh after running a search."));
    byId("last-check").textContent = "Updated " + clock(now());
  }

  function refreshAudit() {
    run(byId("refresh-audit"), async () => {
      const data = await api("audit");
      return () => showAudit(data);
    });
  }

  byId("refresh-audit").addEventListener("click", refreshAudit);
  byId("export").addEventListener("click", () => run(byId("export"), async () => {
    const file = await api("audit/export");
    return () => {
      const a = node("a");
      a.href = URL.createObjectURL(file);
      a.download = "securerag-audit.ndjson";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    };
  }));
})();
