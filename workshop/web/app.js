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
  const storesEl = document.querySelector("#stores");
  const storeDetail = document.querySelector("#store-detail");
  const sellBlock = document.querySelector("#sell-block");
  let selectedStore = null;
  let storeRows = [];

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
        row.digital
          ? "Draft price " + money(row.final_price || row.list_price) + " · " + (row.action || "")
          : "List " + money(row.list_price) + " · cost " + money(row.cost) + " · floor " + money(row.floor_price) + " · competitor " + money(row.competitor_price) + " · " + (row.action || "")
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

  function safeUrl(url) {
    if (typeof url !== "string" || !url.startsWith("https://")) return "";
    try {
      const parsed = new URL(url);
      return parsed.protocol === "https:" ? parsed.href : "";
    } catch (error) {
      return "";
    }
  }

  function statusLabel(status) {
    return ({
      live: "Live",
      unpublished: "Unpublished",
      setup: "Setup",
      not_created: "Not created",
      existing: "Existing account",
      parked: "Parked",
    })[status] || status;
  }

  function renderStores() {
    storesEl.replaceChildren();
    storeRows.forEach((store) => {
      const card = el("article", "store-card" + (selectedStore === store.id ? " is-selected" : ""));
      card.append(el("span", "pill " + store.status, statusLabel(store.status)));
      card.append(el("h2", null, store.platform));
      if (store.handle) card.append(el("p", null, store.handle));
      const blocker = (store.blockers || [])[0];
      if (blocker) card.append(el("p", null, blocker));
      card.addEventListener("click", () => showStore(store.id));
      storesEl.append(card);
    });
  }

  function showStore(id) {
    selectedStore = id;
    const store = storeRows.find((item) => item.id === id);
    renderStores();
    if (!store) {
      storeDetail.hidden = true;
      return;
    }
    briefInput.value = store.brief;
    storeDetail.hidden = false;
    storeDetail.replaceChildren();
    storeDetail.append(el("h3", null, store.platform));
    storeDetail.append(el("p", null, store.sign_in_label));
    if (store.notes) storeDetail.append(el("p", null, store.notes));
    if (store.branding) storeDetail.append(el("p", null, store.branding));
    (store.blockers || []).forEach((blocker) => storeDetail.append(el("p", null, blocker)));
    const href = safeUrl(store.url);
    if (href) {
      const link = el("a", null, store.url_kind === "profile" ? "Open profile" : "Open link");
      link.href = href;
      link.target = "_blank";
      link.rel = "noopener";
      storeDetail.append(link);
    }
    const listing = store.listing || {};
    storeDetail.append(el("p", "draft-flag", listing.paste_ready ? "Draft listing. Nothing has been posted." : "Do not publish."));
    if (listing.warning) storeDetail.append(el("p", null, listing.warning));
    if (listing.paste_ready) {
      const price = listing.price == null ? "" : money(listing.price);
      const block = [listing.title, price, listing.price_note, (listing.tags || []).join(", "), "", listing.description].filter((line) => line != null).join("\n");
      const copy = el("div", "draft-copy", block);
      storeDetail.append(copy);
      (listing.images || []).forEach((image) => {
        const size = image.width ? image.width + "×" + image.height : "";
        storeDetail.append(el("p", "muted", [image.role, image.file, size, image.note].filter(Boolean).join(" · ")));
      });
      const actions = el("div", "store-actions");
      const copyButton = el("button", "text-button", "Copy draft");
      copyButton.type = "button";
      copyButton.addEventListener("click", async (event) => {
        event.stopPropagation();
        try {
          await navigator.clipboard.writeText(copy.textContent || "");
          copyButton.textContent = "Copied";
        } catch (error) {
          copyButton.textContent = "Select the draft above";
        }
      });
      const runButtonLocal = el("button", "text-button", "Run this store");
      runButtonLocal.type = "button";
      runButtonLocal.addEventListener("click", (event) => {
        event.stopPropagation();
        form.requestSubmit();
      });
      actions.append(copyButton, runButtonLocal);
      storeDetail.append(actions);
    }
  }

  const linkedCount = document.querySelector("#linked-count");
  const linkedStores = document.querySelector("#linked-stores");
  const addStoreButton = document.querySelector("#add-store");
  const addStoreForm = document.querySelector("#add-store-form");
  const addStoreError = document.querySelector("#add-store-error");
  const addStoreHint = document.querySelector("#add-store-hint");
  const newPlatform = document.querySelector("#new-platform");

  function renderLinked(payload) {
    if (!linkedStores || !linkedCount) return;
    linkedCount.textContent = String(payload.linked_count ?? 0);
    linkedStores.replaceChildren();
    (payload.connections || []).forEach((store) => {
      const card = el("article", "store-card");
      card.append(el("span", "pill", store.connection));
      card.append(el("h2", null, store.name));
      const products = store.products_label === "not connected"
        ? "Products: not connected"
        : "Products: " + store.products_label;
      const source = store.count_source === "live"
        ? "Live count"
        : store.count_source === "saved snapshot"
          ? "Saved LOAR snapshot"
          : "No saved count";
      card.append(el("p", null, products));
      card.append(el("p", null, source));
      if (store.connection === "waiting for key" && store.secret_name) {
        card.append(el("p", null, "Add " + store.secret_name + " in 1Password. The value is not stored here."));
      }
      if (store.removable) {
        const remove = el("button", "text-button", "Remove");
        remove.type = "button";
        remove.addEventListener("click", async () => {
          if (remove.textContent !== "Confirm remove") {
            remove.textContent = "Confirm remove";
            return;
          }
          const response = await fetch("/api/stores/" + encodeURIComponent(store.id) + "/remove", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({confirm: true}),
          });
          if (response.ok) renderLinked(await response.json());
        });
        card.append(remove);
      }
      linkedStores.append(card);
    });
    if (newPlatform && payload.platforms && !newPlatform.options.length) {
      payload.platforms.forEach((platform) => {
        const option = document.createElement("option");
        option.value = platform.id;
        option.textContent = platform.name;
        option.dataset.secret = platform.secret_name || "";
        option.dataset.needsKey = platform.needs_key ? "1" : "";
        newPlatform.append(option);
      });
    }
  }

  function showAddHint() {
    if (!addStoreHint || !newPlatform) return;
    const selected = newPlatform.selectedOptions[0];
    const secret = selected ? selected.dataset.secret : "";
    if (secret) {
      addStoreHint.hidden = false;
      addStoreHint.textContent = "This platform needs " + secret + ". Add that name in 1Password. Don't paste the key here.";
    } else {
      addStoreHint.hidden = true;
      addStoreHint.textContent = "";
    }
  }

  async function loadStores() {
    try {
      const response = await fetch("/api/stores");
      if (!response.ok) return;
      const payload = await response.json();
      storeRows = payload.stores || [];
      if (sellBlock && payload.brand) sellBlock.textContent = payload.brand.sell_block || "";
      renderStores();
      renderLinked(payload);
    } catch (error) {
      /* The stores board needs the desk server. */
    }
  }

  if (addStoreButton && addStoreForm) {
    addStoreButton.addEventListener("click", () => {
      addStoreForm.hidden = false;
      showAddHint();
    });
    document.querySelector("#cancel-store").addEventListener("click", () => {
      addStoreForm.hidden = true;
      addStoreError.hidden = true;
    });
    newPlatform.addEventListener("change", showAddHint);
    addStoreForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      addStoreError.hidden = true;
      const response = await fetch("/api/stores", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          platform_id: newPlatform.value,
          name: document.querySelector("#new-store-name").value,
          url: document.querySelector("#new-store-url").value,
        }),
      });
      const payload = await response.json();
      if (!response.ok) {
        addStoreError.hidden = false;
        addStoreError.textContent = payload.error || "The store was not saved.";
        return;
      }
      addStoreForm.hidden = true;
      addStoreForm.reset();
      renderLinked(payload);
      loadStores();
    });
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
        body: JSON.stringify({ brief: briefInput.value, mode: "demo", store_id: selectedStore }),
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
      selectedStore = null;
      renderStores();
      storeDetail.hidden = true;
      briefInput.value = button.getAttribute("data-preset") || "";
      form.requestSubmit();
    });
  });

  function renderBrief(brief) {
    const node = document.querySelector("#daily-brief");
    if (!node || !brief) return;
    node.replaceChildren();
    node.append(el("h3", null, brief.headline || "Today"));
    node.append(el("p", null, brief.summary || ""));
    node.append(el("p", "muted", "Demo orders: " + (brief.orders || 0) + ". Charged: no."));
    if (brief.drove_sales) node.append(el("p", null, brief.drove_sales));
    if (brief.next_post) node.append(el("p", null, "Next post: " + brief.next_post));
    if (brief.units && brief.units.line) node.append(el("p", null, brief.units.line));
    (brief.channel_blockers || []).slice(0, 4).forEach((line) => node.append(el("p", null, line)));
  }

  function renderOrders(payload) {
    const node = document.querySelector("#orders");
    if (!node) return;
    node.replaceChildren();
    const orders = (payload && payload.orders) || [];
    if (!orders.length) {
      node.append(el("p", "muted", "No orders yet. A test checkout on the LOAR shop lands here."));
      return;
    }
    orders.forEach((order) => {
      const card = el("article", "panel");
      card.append(el("h3", null, order.id + " · " + order.status));
      card.append(el("p", "muted", "Buyer email stays off this desk."));
      card.append(el("p", "muted", "Total " + money(order.total) + ". Charged: no."));
      if (order.status !== "refunded") {
        const button = el("button", "text-button", "Refund test order");
        button.type = "button";
        button.addEventListener("click", async () => {
          await fetch("/api/orders/" + order.id + "/refund", { method: "POST" });
          loadOrders();
        });
        card.append(button);
      }
      node.append(card);
    });
  }

  async function loadBrief() {
    if (dataMode() === "real") return;
    try {
      const response = await fetch("/api/brief");
      if (response.ok) renderBrief(await response.json());
    } catch (error) {
      /* The brief needs the desk server. */
    }
  }

  async function loadOrders() {
    try {
      const response = await fetch("/api/orders");
      if (response.ok) renderOrders(await response.json());
    } catch (error) {
      /* Orders need the desk server. */
    }
  }

  function moneyOrDash(value) {
    return value == null ? "—" : money(value);
  }

  function renderLedger(summary, events) {
    const totals = document.querySelector("#ledger-totals");
    if (totals && summary) {
      totals.replaceChildren();
      [["Sales", summary.sales], ["Fees", summary.fees], ["Goods", summary.cogs], ["Ads", summary.ads], ["Profit", summary.profit]].forEach((pair) => {
        const cell = el("div");
        cell.append(el("span", null, pair[0]));
        cell.append(el("strong", null, money(pair[1] || 0)));
        totals.append(cell);
      });
    }
    const body = document.querySelector("#ledger-stores");
    if (body && summary) {
      body.replaceChildren();
      (summary.by_store || []).forEach((row) => {
        const tr = document.createElement("tr");
        [row.platform || row.store_id, money(row.sales), money(row.fees), money(row.refunds), money(row.payouts)].forEach((text) => {
          tr.append(el("td", null, String(text)));
        });
        body.append(tr);
      });
    }
    const health = document.querySelector("#health");
    if (health && summary) {
      health.replaceChildren();
      const alerts = summary.health || [];
      if (!alerts.length) health.append(el("p", null, "No listing alerts."));
      alerts.forEach((item) => {
        health.append(el("p", null, item.title + " · " + (item.problems || []).join(", ") + (item.stock == null ? "" : " · stock " + item.stock)));
      });
    }
    const storeSelect = document.querySelector("#filter-store");
    if (storeSelect && storeSelect.options.length === 1 && summary) {
      (summary.by_store || []).forEach((row) => {
        const option = document.createElement("option");
        option.value = row.store_id;
        option.textContent = row.platform || row.store_id;
        storeSelect.append(option);
      });
    }
    const content = document.querySelector("#content-revenue");
    if (content && summary) {
      content.replaceChildren();
      const rows = summary.by_content || [];
      if (!rows.length) {
        const empty = document.createElement("tr");
        empty.append(el("td", null, "No tracked content yet."));
        content.append(empty);
      }
      rows.forEach((row) => {
        const tr = document.createElement("tr");
        [row.channel || "", row.title || row.content_id, money(row.sales || 0), String(row.clicks || 0)].forEach((text) => {
          tr.append(el("td", null, text));
        });
        content.append(tr);
      });
    }
    const timeline = document.querySelector("#ledger-timeline");
    if (!timeline) return;
    timeline.replaceChildren();
    (events || []).forEach((event) => {
      const item = el("li");
      item.append(el("b", null, (event.platform || event.store_id) + " · " + event.type));
      const bits = [event.timestamp, event.title, event.source];
      if (event.channel) bits.push(event.channel);
      if (event.content_id) bits.push(event.content_id);
      if (event.amount != null && event.type !== "click") bits.push(money(event.amount));
      if (event.type === "click") bits.push((event.amount || 1) + " clicks");
      item.append(document.createTextNode(bits.filter(Boolean).join(" · ")));
      timeline.append(item);
    });
  }

  let workspaceId = "loar";

  function markWorkspace() {
    document.querySelectorAll("[data-workspace]").forEach((button) => {
      button.classList.toggle("is-selected", button.getAttribute("data-workspace") === workspaceId);
    });
  }

  async function loadLedger() {
    const store = document.querySelector("#filter-store");
    const kind = document.querySelector("#filter-type");
    const since = document.querySelector("#filter-since");
    const until = document.querySelector("#filter-until");
    const params = new URLSearchParams();
    params.set("workspace", workspaceId);
    if (store && store.value) params.set("store", store.value);
    if (kind && kind.value) params.set("type", kind.value);
    if (since && since.value) params.set("since", since.value);
    if (until && until.value) params.set("until", until.value);
    const suffix = params.toString() ? "?" + params.toString() : "";
    try {
      const summaryResponse = await fetch("/api/ledger/summary" + suffix);
      const eventsResponse = await fetch("/api/ledger" + suffix);
      if (summaryResponse.ok && eventsResponse.ok) {
        const eventsPayload = await eventsResponse.json();
        renderLedger(await summaryResponse.json(), eventsPayload.events);
        const inbox = document.querySelector("#inbox");
        if (inbox) {
          inbox.replaceChildren();
          const notes = (eventsPayload.events || []).filter((event) => event.type === "message" || event.type === "review");
          if (!notes.length) inbox.append(el("p", null, "No messages or reviews in this view."));
          notes.forEach((event) => inbox.append(el("p", null, event.type + ": " + event.title)));
        }
      }
    } catch (error) {
      /* The ledger needs the desk server. */
    }
  }

  document.querySelectorAll("[data-workspace]").forEach((button) => {
    button.addEventListener("click", () => {
      workspaceId = button.getAttribute("data-workspace") || "loar";
      const store = document.querySelector("#filter-store");
      if (store) {
        store.value = "";
        while (store.options.length > 1) store.remove(1);
      }
      markWorkspace();
      loadLedger();
      loadAdvisor();
    });
  });
  markWorkspace();

  async function loadAdvisor() {
    try {
      const response = await fetch("/api/advisor?workspace=" + workspaceId);
      if (!response.ok) return;
      const payload = await response.json();
      const node = document.querySelector("#advisor-out");
      if (!node) return;
      node.replaceChildren();
      node.append(el("h3", null, payload.headline || "Today"));
      node.append(el("p", null, payload.summary || ""));
      (payload.anomalies || []).forEach((line) => node.append(el("p", null, line)));
    } catch (error) {
      /* The advisor needs the desk server. */
    }
  }

  const askForm = document.querySelector("#ask-form");
  if (askForm) {
    askForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const question = document.querySelector("#ask");
      const response = await fetch("/api/advisor/ask", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({workspace: workspaceId, question: question ? question.value : ""})
      });
      if (!response.ok) return;
      const payload = await response.json();
      const node = document.querySelector("#advisor-out");
      if (node) {
        node.replaceChildren();
        node.append(el("p", null, payload.answer || ""));
        node.append(el("p", "muted", "Posted: no"));
      }
    });
  }
  const draftButton = document.querySelector("#draft-reply");
  if (draftButton) {
    draftButton.addEventListener("click", async () => {
      const response = await fetch("/api/advisor/draft", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({workspace: workspaceId, kind: "reply"})
      });
      if (!response.ok) return;
      const draft = await response.json();
      const node = document.querySelector("#advisor-out");
      if (!node) return;
      node.replaceChildren();
      node.append(el("p", null, draft.body || ""));
      node.append(el("p", "muted", "Status: " + draft.status + ". Sent: no"));
      const approveButton = el("button", "text-button", "Approve draft");
      approveButton.type = "button";
      approveButton.addEventListener("click", async () => {
        const approved = await fetch("/api/advisor/drafts/" + draft.id + "/approve", {method: "POST"});
        if (!approved.ok) return;
        const result = await approved.json();
        node.append(el("p", null, "Approved. Sent: " + (result.posted ? "yes" : "no")));
      });
      node.append(approveButton);
    });
  }

  const ledgerForm = document.querySelector("#ledger-filters");
  if (ledgerForm) {
    ledgerForm.addEventListener("submit", (event) => {
      event.preventDefault();
      loadLedger();
    });
  }

  function renderSocial(payload) {
    const accounts = document.querySelector("#social-accounts");
    if (accounts) {
      accounts.replaceChildren();
      (payload.board.accounts || []).forEach((account) => {
        const card = el("article", "panel");
        card.append(el("h3", null, account.name + " " + account.handle));
        card.append(el("p", null, account.followers + " followers · growth " + account.growth));
        card.append(el("p", "muted", account.cadence + (account.top_post ? " · " + account.top_post : "")));
        card.append(el("p", "muted", account.source + " · " + account.kind + " · sample"));
        accounts.append(card);
      });
    }
    const top = document.querySelector("#social-top");
    if (top) {
      top.replaceChildren();
      (payload.top.content || []).forEach((item) => {
        top.append(el("p", null, item.channel + " · " + item.title + " · " + money(item.sales || 0) + " · " + (item.views || 0) + " views"));
      });
    }
    const calendar = document.querySelector("#social-calendar");
    if (calendar) {
      calendar.replaceChildren();
      (payload.calendar.items || []).forEach((item) => {
        calendar.append(el("p", null, item.when + " · " + item.status + " · " + item.title + " · " + item.product));
      });
    }
  }

  async function loadSocial() {
    try {
      const response = await fetch("/api/social");
      if (response.ok) renderSocial(await response.json());
    } catch (error) {
      /* Social needs the desk server. */
    }
  }

  const linkForm = document.querySelector("#link-form");
  const socialOut = document.querySelector("#social-out");
  function showSocial(payload) {
    if (!socialOut) return;
    socialOut.replaceChildren();
    if (payload.path) socialOut.append(el("p", null, "Link " + payload.path + " → " + payload.target));
    if (payload.title) socialOut.append(el("p", null, payload.title));
    if (payload.description) socialOut.append(el("p", null, payload.description));
    if (payload.shorts_script) socialOut.append(el("p", null, payload.shorts_script));
    if (!payload.description && !payload.shorts_script) {
      if (payload.body) socialOut.append(el("p", null, payload.body));
      else if (payload.draft && payload.draft.body) socialOut.append(el("p", null, payload.draft.body));
    }
    socialOut.append(el("p", null, "Posted: no"));
  }
  if (linkForm) {
    linkForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const response = await fetch("/api/social/link", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          channel: document.querySelector("#link-channel").value,
          product: document.querySelector("#link-product").value
        })
      });
      if (response.ok) showSocial(await response.json());
    });
  }
  const draftPost = document.querySelector("#draft-post");
  if (draftPost) {
    draftPost.addEventListener("click", async () => {
      const response = await fetch("/api/social/draft", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          kind: "post",
          channel: document.querySelector("#link-channel").value,
          product: document.querySelector("#link-product").value
        })
      });
      if (response.ok) showSocial(await response.json());
    });
  }
  const draftVideo = document.querySelector("#draft-video");
  if (draftVideo) {
    draftVideo.addEventListener("click", async () => {
      const response = await fetch("/api/social/draft", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({kind: "video", product: document.querySelector("#link-product").value})
      });
      if (response.ok) showSocial(await response.json());
    });
  }

  let unitBoard = [];
  let unitSort = {key: "profit", dir: -1};
  let selectedUnit = "";

  function marginText(value) {
    return value == null ? "—" : Math.round(value * 1000) / 10 + "%";
  }

  function chartLines(node, series, keys, captionText) {
    if (!node) return;
    const rows = series || [];
    if (!rows.length) {
      node.textContent = "No daily rows yet.";
      return;
    }
    if (keys.indexOf("income") >= 0 && rows.every((row) => row.income == null && row.profit == null)) {
      node.textContent = "Revenue was not published for this range.";
      return;
    }
    const width = 520;
    const height = 180;
    const values = rows.flatMap((row) => keys.map((key) => row[key] || 0));
    const min = Math.min(0, ...values);
    const max = Math.max(1, ...values);
    const span = max - min || 1;
    const step = width / Math.max(rows.length - 1, 1);
    function points(key) {
      return rows.map((row, index) => {
        const x = Math.round(index * step);
        const y = Math.round(height - 16 - (((row[key] || 0) - min) / span) * (height - 32));
        return x + "," + y;
      }).join(" ");
    }
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    svg.setAttribute("class", "chart");
    svg.setAttribute("role", "img");
    keys.forEach((key) => {
      const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
      line.setAttribute("points", points(key));
      line.setAttribute("class", "line " + (key === "profit" ? "profit" : key === "views" ? "views" : "income"));
      svg.append(line);
    });
    node.replaceChildren(svg);
    const caption = document.createElement("p");
    caption.className = "muted";
    caption.textContent = captionText + " " + rows[0].day + " to " + rows[rows.length - 1].day + ".";
    node.append(caption);
  }

  function renderUnits() {
    const body = document.querySelector("#unit-rows");
    if (!body) return;
    const rows = unitBoard.slice().sort((a, b) => {
      const left = a[unitSort.key];
      const right = b[unitSort.key];
      if (typeof left === "string" || typeof right === "string") {
        return String(left || "").localeCompare(String(right || "")) * unitSort.dir;
      }
      return ((left || 0) - (right || 0)) * unitSort.dir;
    });
    body.replaceChildren();
    rows.forEach((unit) => {
      const tr = document.createElement("tr");
      tr.tabIndex = 0;
      if (unit.id === selectedUnit) tr.classList.add("is-selected");
      const audienceCell = unit.audience && unit.audience.available === false ? "Not available" : (unit.audience && unit.audience.available ? String(unit.audience.value) : (unit.audience_growth == null ? "—" : String(unit.audience_growth)));
      const label = unit.personal ? unit.name + " · owner" : unit.name;
      const profitCell = unit.profit == null && dataMode() === "real" ? "Not available" : metricText(unit.profit, "money");
      const revenueCell = metricText(unit.revenue != null ? unit.revenue : unit.income, "money");
      [label, unit.kind, revenueCell === "" ? "Not available" : revenueCell, unit.costs == null && dataMode() === "real" ? "Not available" : metricText(unit.costs, "money"), profitCell, dataMode() === "real" ? "Not available" : metricText(unit.margin, "margin"), audienceCell, unit.status || unit.source].forEach((text) => {
        tr.append(el("td", null, text));
      });
      tr.addEventListener("click", () => openUnit(unit.id));
      tr.addEventListener("keydown", (event) => {
        if (event.key === "Enter") openUnit(unit.id);
      });
      body.append(tr);
    });
  }

  function renderRealDetail(unit) {
    const node = document.querySelector("#unit-detail");
    if (!node || !unit) return;
    node.hidden = false;
    node.replaceChildren();
    node.append(el("h3", null, unit.name + (unit.personal ? " · owner/personal" : "")));
    node.append(el("p", null, unit.status || ""));
    [["Audience", unit.audience], ["Views", unit.views], ["Engagement", unit.engagement], ["Revenue", unit.revenue], ["Orders", unit.orders]].forEach((pair) => {
      const metric = pair[1] || {};
      node.append(el("p", null, pair[0] + ": " + (metric.available ? String(metric.value) : "Not available")));
      if (!metric.available) node.append(el("p", "muted", (metric.reason || "") + (metric.hint ? " " + metric.hint : "")));
    });
    if (unit.needs_login) node.append(el("p", "muted", "Needs a key or a login: " + unit.needs_login));
    node.scrollIntoView({block: "nearest"});
  }

  async function openUnit(unitId) {
    if (dataMode() === "real") {
      selectedUnit = unitId;
      renderUnits();
      renderRealDetail(unitBoard.find((item) => item.id === unitId));
      return;
    }
    const response = await fetch("/api/units/" + encodeURIComponent(unitId) + rangeQuery());
    if (!response.ok) return;
    const payload = await response.json();
    selectedUnit = unitId;
    renderUnits();
    const node = document.querySelector("#unit-detail");
    if (!node) return;
    node.hidden = false;
    node.replaceChildren();
    const unit = payload.unit;
    const pnl = payload.pnl || {};
    node.append(el("h3", null, unit.name));
    node.append(el("p", "muted", unit.metrics_note));
    (payload.metrics || []).forEach((metric) => {
      const value = metric.value == null ? "—" : String(metric.value);
      node.append(el("p", null, metric.name + " " + value + " · " + metric.source));
      node.append(el("p", "muted", metric.note));
    });
    node.append(el("p", null, "Sales " + money(pnl.sales || 0) + " · ad revenue " + money(pnl.ad_revenue || 0) + " · sponsorships " + money(pnl.sponsorships || 0) + " · creator payouts " + money(pnl.creator_payouts || 0)));
    node.append(el("p", null, "Tools " + money(pnl.tools || 0) + " · ads " + money(pnl.ads || 0) + " · contractors " + money(pnl.contractors || 0) + " · goods " + money(pnl.cogs || 0)));
    node.append(el("p", null, "Profit " + money(pnl.profit != null ? pnl.profit : unit.profit) + " · margin " + marginText(pnl.margin != null ? pnl.margin : unit.margin) + " · influenced shop sales " + money(pnl.influenced_sales || 0)));
    node.scrollIntoView({block: "nearest"});
  }

  function dataMode() {
    const mode = document.querySelector("#data-mode");
    return mode && mode.value === "sample" ? "sample" : "real";
  }

  function metricText(metric, kind) {
    if (metric && typeof metric === "object" && Object.prototype.hasOwnProperty.call(metric, "available")) {
      if (!metric.available) return "Not available";
      if (kind === "money") return money(metric.value);
      if (kind === "margin") return marginText(metric.value);
      return String(metric.value);
    }
    if (kind === "money") return money(metric);
    if (kind === "margin") return marginText(metric);
    return metric == null ? "—" : String(metric);
  }

  function rangeQuery() {
    const since = document.querySelector("#range-since");
    const until = document.querySelector("#range-until");
    const personal = document.querySelector("#include-personal");
    const params = new URLSearchParams();
    params.set("mode", dataMode());
    if (personal && personal.checked) params.set("include_personal", "1");
    if (since && since.value) params.set("since", since.value);
    if (until && until.value) params.set("until", until.value);
    return "?" + params.toString();
  }

  function renderBreakdown(payload) {
    const node = document.querySelector("#source-breakdown");
    if (!node) return;
    node.replaceChildren();
    [["Audience", "audience"], ["Engagement", "engagement"], ["Revenue", "revenue"]].forEach((pair) => {
      node.append(el("h3", null, pair[0]));
      (payload.sources[pair[1]] || []).slice(0, 4).forEach((row) => {
        const shown = row.available === false ? "Not available" : (pair[1] === "revenue" ? money(row.value) : String(row.value));
        node.append(el("p", null, row.name + " " + shown + " · " + (row.available === false ? "not available" : row.source)));
      });
    });
  }

  async function loadUnits() {
    try {
      const query = rangeQuery();
      const response = await fetch("/api/brands/loar" + query);
      const compared = await fetch("/api/brands/compare" + query);
      if (!response.ok) return;
      const payload = await response.json();
      const totals = payload.totals || {};
      const title = document.querySelector("#brand-name");
      if (title && payload.brand) title.textContent = payload.brand.name;
      const kpi = document.querySelector("#kpi");
      if (kpi) {
        kpi.replaceChildren();
        const kinds = {Revenue: "money", Profit: "money", Margin: "margin"};
        [
          ["Revenue", totals.revenue],
          ["Profit", totals.profit],
          ["Margin", totals.margin],
          ["Audience", totals.audience],
          ["Growth", totals.audience_growth],
          ["Views", totals.views],
          ["Engagement", totals.engagement],
          ["Orders", totals.orders]
        ].forEach((pair) => {
          const card = el("div");
          card.append(el("span", null, pair[0]));
          const shown = metricText(pair[1], kinds[pair[0]] || "count");
          card.append(el("strong", shown === "Not available" ? "unavailable" : null, shown));
          kpi.append(card);
        });
      }
      renderBreakdown(payload);
      const compareNode = document.querySelector("#brand-compare");
      if (compareNode && compared.ok) {
        const comparison = await compared.json();
        compareNode.replaceChildren();
        compareNode.append(el("p", null, comparison.line || ""));
        (comparison.brands || []).forEach((brand) => {
          compareNode.append(el("p", null, brand.name + " · revenue " + metricText(brand.revenue, "money") + " · profit " + metricText(brand.profit, "money") + " · audience " + metricText(brand.audience, "count")));
        });
      }
      const insight = document.querySelector("#unit-insight");
      if (insight && payload.insight) insight.textContent = payload.insight.line;
      chartLines(document.querySelector("#chart-money"), payload.series, ["income", "profit"], "Pale line is revenue. Bright line is profit.");
      chartLines(document.querySelector("#chart-views"), payload.series, ["views"], "Views across the brand.");
      const products = document.querySelector("#top-products");
      if (products) {
        products.replaceChildren();
        (payload.top_products || []).forEach((item) => {
          const productLine = item.listings != null ? item.name + " · " + item.listings + " listings · " + item.status : item.name + " · " + money(item.revenue) + " · " + item.orders + " orders";
          products.append(el("p", null, productLine));
        });
      }
      const top = document.querySelector("#chart-content");
      if (top) {
        top.replaceChildren();
        (payload.top_content || []).forEach((item) => {
          const views = item.views == null ? "views not available" : item.views + " views";
          const sales = item.sales == null ? "" : " · " + money(item.sales);
          top.append(el("p", null, item.title + sales + " · " + views));
        });
      }
      const timeline = document.querySelector("#brand-timeline");
      if (timeline) {
        timeline.replaceChildren();
        (payload.timeline || []).forEach((item) => {
          const row = el("li");
          row.append(el("b", null, item.unit + " · " + item.type));
          row.append(document.createTextNode([item.timestamp, item.title, item.amount == null ? "" : money(item.amount)].filter(Boolean).join(" · ")));
          timeline.append(row);
        });
      }
      unitBoard = payload.units || [];
      renderUnits();
      const brief = document.querySelector("#daily-brief");
      if (brief && dataMode() === "real") {
        brief.replaceChildren();
        brief.append(el("h3", null, "Public snapshot"));
        brief.append(el("p", null, (payload.insight && payload.insight.line) || ""));
        brief.append(el("p", "muted", "Practice checkout, sales, and the sample profit and loss stay on the Sample switch."));
      } else {
        loadBrief();
      }
    } catch (error) {
      /* The dashboard needs the desk server. */
    }
  }

  const rangeForm = document.querySelector("#range-form");
  if (rangeForm) {
    rangeForm.addEventListener("submit", (event) => {
      event.preventDefault();
      loadUnits();
    });
  }

  document.querySelectorAll("#unit-table th").forEach((header) => {
    header.addEventListener("click", () => {
      const key = header.getAttribute("data-sort");
      if (!key) return;
      unitSort = {key: key, dir: unitSort.key === key ? unitSort.dir * -1 : -1};
      document.querySelectorAll("#unit-table th").forEach((item) => {
        const itemKey = item.getAttribute("data-sort");
        item.setAttribute("aria-sort", itemKey === key ? (unitSort.dir < 0 ? "descending" : "ascending") : "none");
      });
      renderUnits();
    });
  });

  loadStores();
  loadBrief();
  loadOrders();
  loadLedger();
  loadAdvisor();
  loadSocial();
  loadUnits();
  setInterval(loadOrders, 4000);
  boot();
})();
