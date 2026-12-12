(function () {
  const form = document.querySelector("#brief-form");
  const briefInput = document.querySelector("#brief");
  const runButton = document.querySelector("#run-button");
  const formError = document.querySelector("#form-error");
  const log = document.querySelector("#log");
  const research = document.querySelector("#research");
  const conflicts = document.querySelector("#conflicts");
  const matrix = document.querySelector("#matrix");
  const checks = document.querySelector("#checks");
  const signoff = document.querySelector("#signoff");
  const meter = document.querySelector("#meter");
  const leakCount = document.querySelector("#leak-count");
  const leakLine = document.querySelector("#leak-line");
  const frame = document.querySelector("#store-frame");
  const frameEmpty = document.querySelector("#frame-empty");
  const storeLink = document.querySelector("#store-link");

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function money(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return "";
    return number.toLocaleString("en-US", { style: "currency", currency: "USD" });
  }

  function names(list) {
    return list && list.length ? list.join(", ") : "none";
  }

  function markAgents(events) {
    const seen = new Set((events || []).map((event) => event.agent));
    const latest = events && events.length ? events[events.length - 1].agent : "";
    document.querySelectorAll(".seat").forEach((seat) => {
      const agent = seat.getAttribute("data-agent");
      seat.classList.toggle("is-done", seen.has(agent) && agent !== latest);
      seat.classList.toggle("is-active", agent === latest);
      const state = seat.querySelector(".state");
      if (!state) return;
      state.textContent = agent === latest ? "Working" : seen.has(agent) ? "Reported" : "Idle";
    });
    if (events && events.length && events[events.length - 1].agent === "leak-check") {
      document.querySelectorAll(".seat.is-active").forEach((seat) => {
        seat.classList.remove("is-active");
        seat.classList.add("is-done");
        const state = seat.querySelector(".state");
        if (state) state.textContent = "Reported";
      });
    }
  }

  function renderEvents(events) {
    log.replaceChildren();
    (events || []).forEach((event) => {
      const item = el("li");
      item.append(el("b", null, event.agent || "desk"));
      item.append(document.createTextNode(event.message || ""));
      const meta = el("span", null, "secrets: " + names(event.secrets));
      item.append(meta);
      log.append(item);
    });
    log.scrollTop = log.scrollHeight;
  }

  function renderResearch(run) {
    research.replaceChildren();
    const demand = run.demand || {};
    if (!demand.summary && run.status === "running") {
      research.append(el("p", "muted", "The desk is still reading the brief."));
      return;
    }
    if (!demand.summary) {
      research.append(el("p", "muted", "Run a brief to read the niche, the catalog, and the margin decisions."));
      return;
    }
    research.append(el("h3", null, "Demand"));
    research.append(el("p", null, demand.summary));
    if (demand.model_note) research.append(el("p", null, "Model note: " + demand.model_note));
    const cap = demand.price_cap == null ? "no cap" : money(demand.price_cap);
    research.append(el("p", "muted", "Audience: " + (demand.audience || "") + " Cap: " + cap + ". Score " + (demand.demand_score ?? "—") + "/100."));
    const catalog = run.catalog || {};
    if (catalog.source) {
      research.append(el("h3", null, "Catalog"));
      research.append(el("p", null, catalog.count + " products from " + catalog.source + "."));
    }
    if (run.note) {
      research.append(el("h3", null, "Assortment"));
      research.append(el("p", null, run.note));
    }
    const rack = el("div", "rack");
    (run.accepted || []).forEach((product) => {
      const row = el("div");
      row.append(el("span", null, product.title || ""));
      row.append(el("strong", null, money(product.final_price)));
      rack.append(row);
    });
    if (run.accepted && run.accepted.length) research.append(rack);
  }

  function renderConflicts(run) {
    conflicts.replaceChildren();
    const rows = run.conflicts || [];
    if (!rows.length) {
      conflicts.append(el("p", "muted", run.status === "done" ? "No price fought the margin floor." : "Conflicts show up here when pricing and the floor disagree."));
      return;
    }
    rows.forEach((row) => {
      const card = el("article", "conflict " + (row.action || ""));
      const title = el("strong", null, row.title || "SKU");
      card.append(title);
      const math = el(
        "p",
        null,
        "List " + money(row.list_price) + " · cost " + money(row.cost) + " · floor " + money(row.floor_price) + " · competitor " + money(row.competitor_price) + " · " + (row.action || "")
      );
      card.append(math);
      card.append(el("p", null, row.reason || ""));
      conflicts.append(card);
    });
  }

  function renderMatrix(run) {
    matrix.replaceChildren();
    (run.matrix || []).forEach((row) => {
      const tr = document.createElement("tr");
      tr.append(el("td", null, row.agent || ""));
      const policy = el("td");
      policy.append(el("code", null, names(row.granted)));
      const seen = el("td");
      seen.append(el("code", null, names(row.seen)));
      tr.append(policy, seen);
      matrix.append(tr);
    });
  }

  function renderChecks(run) {
    checks.replaceChildren();
    (run.checklist || []).forEach((item) => {
      const li = el("li");
      li.append(el("span", null, item.label || ""));
      li.append(el("span", item.ready ? "ready" : "wait", item.ready ? "Ready" : "Not yet"));
      checks.append(li);
    });
  }

  function renderStore(run) {
    if (run.store_path && run.status === "done") {
      frame.hidden = false;
      frameEmpty.hidden = true;
      if (frame.getAttribute("src") !== run.store_path) frame.setAttribute("src", run.store_path);
      storeLink.hidden = false;
      storeLink.setAttribute("href", run.store_path);
      return;
    }
    frame.hidden = true;
    storeLink.hidden = true;
    frameEmpty.hidden = false;
  }

  function render(run) {
    const events = run.events || [];
    renderEvents(events);
    markAgents(events);
    renderResearch(run);
    renderConflicts(run);
    renderMatrix(run);
    renderChecks(run);
    if (run.signoff) {
      signoff.hidden = false;
      signoff.textContent = run.signoff;
    } else {
      signoff.hidden = true;
    }
    const count = run.leak ? run.leak.secrets_leaked : null;
    if (count == null) {
      leakCount.textContent = run.status === "running" ? "…" : "—";
      leakLine.textContent = run.status === "running" ? "Checking outputs" : "Waiting for a run";
      meter.classList.remove("is-clean", "is-bad");
    } else {
      leakCount.textContent = String(count);
      leakLine.textContent = run.leak_line || ("secrets leaked: " + count);
      meter.classList.toggle("is-clean", count === 0);
      meter.classList.toggle("is-bad", count > 0);
    }
    if (run.error) {
      formError.hidden = false;
      formError.textContent = run.error;
    }
    renderStore(run);
  }

  async function poll(id) {
    const started = Date.now();
    while (Date.now() - started < 90000) {
      const response = await fetch("/api/runs/" + id);
      if (!response.ok) throw new Error("The run could not be read.");
      const run = await response.json();
      render(run);
      if (run.status && run.status !== "running") return run;
      await new Promise((resolve) => setTimeout(resolve, 400));
    }
    throw new Error("The run took too long.");
  }

  async function boot() {
    try {
      const latest = await fetch("/api/runs/latest");
      if (latest.ok) {
        render(await latest.json());
        return;
      }
    } catch (error) {
      /* Static snapshot is the fallback when this page is opened without the desk server. */
    }
    try {
      const snapshot = await fetch("snapshot.json");
      if (snapshot.ok) render(await snapshot.json());
    } catch (error) {
      /* The idle org chart is already on the page. */
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    formError.hidden = true;
    runButton.disabled = true;
    try {
      const response = await fetch("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ brief: briefInput.value, mode: "demo" }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "The desk could not start.");
      await poll(payload.id);
    } catch (error) {
      formError.hidden = false;
      formError.textContent = error.message || "The desk could not start.";
    } finally {
      runButton.disabled = false;
    }
  });

  document.querySelectorAll("[data-preset]").forEach((button) => {
    button.addEventListener("click", () => {
      briefInput.value = button.getAttribute("data-preset") || "";
      form.requestSubmit();
    });
  });

  boot();
})();
