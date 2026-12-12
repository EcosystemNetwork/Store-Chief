(function () {
  const pages = document.querySelectorAll(".page");
  const title = document.querySelector("#page-title");
  let connections = [];
  let platforms = [];
  let selected = "";
  let drafts = [];

  function api(url, options) {
    const init = options ? { ...options } : {};
    init.credentials = "same-origin";
    return fetch(url, init);
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function pill(store) {
    const connection = store.connection;
    if (connection === "linked") return ["Connected", "pill connected"];
    if (connection === "tracked by email") return ["Sales come by email", "pill"];
    if (connection === "waiting for key" || (connection === "not linked" && store.secret_name)) return ["Needs your key", "pill key"];
    return ["Not connected", "pill"];
  }

  function money(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return "not connected";
    return number.toLocaleString("en-US", { style: "currency", currency: "USD" });
  }

  function show(page) {
    pages.forEach((node) => node.classList.toggle("is-on", node.id === page));
    document.querySelectorAll("[data-page]").forEach((button) => {
      const on = button.getAttribute("data-page") === page;
      if (button.closest(".nav")) button.setAttribute("aria-current", on ? "page" : "false");
    });
    const current = document.getElementById(page);
    const name = current ? current.getAttribute("data-title") : "Overview";
    title.textContent = name;
    document.title = name + " — Store Chief";
  }

  document.querySelectorAll("[data-page]").forEach((button) => {
    button.addEventListener("click", () => show(button.getAttribute("data-page")));
  });

  function keyLine(store) {
    const line = el("p", "key-note");
    line.hidden = true;
    line.textContent = store.secret_name
      ? "Add " + store.secret_name + " in 1Password. Don't paste the key here."
      : "This store does not use an API key.";
    return line;
  }

  function storeRow(store) {
    const wrap = document.createElement("div");
    const row = el("div", "row");
    const left = el("div", "name");
    left.append(el("span", "material-symbols-outlined", "storefront"));
    const label = el("div");
    label.append(el("div", null, store.name));
    const count = store.products_label === "not connected" ? "not connected" : store.products_label + " products";
    const source = store.count_source === "live" ? "Live count" : store.count_source === "saved snapshot" ? "Saved LOAR snapshot" : "No saved count";
    label.append(el("div", "muted", count + " · " + source));
    left.append(label);
    const right = el("div", "meta");
    const [text, className] = pill(store);
    const badge = el("span", className, text);
    if (className.includes("connected")) badge.prepend(el("span", "dot"));
    right.append(badge);
    const note = keyLine(store);
    if (store.secret_name && store.connection !== "linked" && store.connection !== "tracked by email") {
      const add = el("button", "linkish", "Add key");
      add.type = "button";
      add.addEventListener("click", () => { note.hidden = !note.hidden; });
      right.append(add);
    }
    if (store.removable) {
      const remove = el("button", "linkish", "Remove");
      remove.type = "button";
      remove.addEventListener("click", async () => {
        if (remove.textContent !== "Confirm remove") {
          remove.textContent = "Confirm remove";
          return;
        }
        const response = await api("/api/stores/" + encodeURIComponent(store.id) + "/remove", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ confirm: true }),
        });
        if (response.ok) applyStores(await response.json());
      });
      right.append(remove);
    }
    row.append(left, right);
    wrap.append(row, note);
    return wrap;
  }

  function renderStores() {
    const list = document.querySelector("#store-list");
    list.replaceChildren();
    if (!connections.length) {
      list.append(el("div", "empty", "No stores yet. Add a store to begin."));
      return;
    }
    connections.forEach((store) => list.append(storeRow(store)));
    renderTabs();
  }

  function renderTabs() {
    const tabs = document.querySelector("#store-tabs");
    tabs.replaceChildren();
    connections.forEach((store, index) => {
      const button = el("button", null, store.name);
      button.type = "button";
      button.setAttribute("role", "tab");
      button.setAttribute("aria-selected", store.id === selected || (!selected && index === 0) ? "true" : "false");
      button.addEventListener("click", () => {
        selected = store.id;
        renderTabs();
        renderStoreDetail();
      });
      tabs.append(button);
    });
    if (!selected && connections[0]) selected = connections[0].id;
    renderStoreDetail();
  }

  function renderStoreDetail() {
    const store = connections.find((item) => item.id === selected) || connections[0];
    const summary = document.querySelector("#store-summary");
    const products = document.querySelector("#store-products");
    summary.replaceChildren();
    products.replaceChildren();
    if (!store) {
      summary.append(el("div", "empty", "Add a store to see its products."));
      return;
    }
    const [status] = pill(store);
    const count = store.products_label === "not connected" ? "products are not connected" : store.products_label + " products";
    const line = el("div", "empty");
    const text = el(
      "p",
      null,
      store.name
        + (store.handle ? " (" + store.handle + ")" : "")
        + " is "
        + status.toLowerCase()
        + ". "
        + count
        + ". Followers "
        + (store.followers_label || "not connected")
        + ". Last activity "
        + (store.last_activity || "not connected")
        + ". Sales are not connected."
    );
    line.append(text);
    if (store.profile_url) {
      const link = el("a", null, store.profile_url);
      link.href = store.profile_url;
      link.target = "_blank";
      link.rel = "noopener";
      line.append(link);
    }
    if (store.next_step) line.append(el("p", "muted", "Still needed to sell: " + store.next_step));
    summary.append(line);
    const query = (document.querySelector("#product-search").value || "").toLowerCase();
    const rows = store.id === "store-chief" ? drafts : [];
    const matched = rows.filter((item) => item.title.toLowerCase().includes(query));
    if (!matched.length) {
      const box = el("div", "empty");
      const message = store.kind === "shop" || store.empty_state === "No products yet"
        ? "No products yet."
        : "No product list is connected for " + store.name + ".";
      box.append(el("p", null, message));
      if (store.next_step) box.append(el("p", "muted", store.next_step));
      if (store.secret_name && store.connection !== "linked") {
        const add = el("button", "ghost", "Add key");
        add.type = "button";
        add.addEventListener("click", () => {
          box.append(el("p", "key-note", "Add " + store.secret_name + " in 1Password. Don't paste the key here."));
        });
        box.append(add);
      }
      products.append(box);
      return;
    }
    const table = document.createElement("table");
    const head = document.createElement("tr");
    ["Product", "Price", "Status", "Sales", "Earned"].forEach((label, index) => {
      head.append(el("th", index > 2 ? "num" : "", label));
    });
    table.append(head);
    matched.forEach((item) => {
      const row = document.createElement("tr");
      row.append(el("td", null, item.title), el("td", "num", money(item.price)), el("td", null, "Draft"), el("td", "num", "not connected"), el("td", "num", "not connected"));
      table.append(row);
    });
    products.append(table);
  }

  function renderHeadline(payload) {
    const headline = document.querySelector("#headline");
    headline.replaceChildren();
    headline.append("You have ");
    headline.append(el("span", "num", String(payload.linked_count)));
    headline.append(" stores linked, ");
    headline.append(el("span", "num", payload.products.label));
    headline.append(" products, and ");
    const sales = el("span", "money", payload.sales_month.label);
    headline.append(sales);
    headline.append(" in sales this month.");
  }

  function renderSales(payload) {
    const box = document.querySelector("#recent-sales");
    const best = document.querySelector("#best-sellers");
    box.replaceChildren();
    best.replaceChildren();
    if (!payload.recent_sales.length) {
      box.append(el("div", "empty", "No sales are connected for this month. Add a store key, or wait for sales that come by email."));
      best.append(el("div", "empty", "No best sellers yet. Product sales are not connected."));
      return;
    }
    payload.recent_sales.forEach((sale) => {
      const row = el("div", "sale");
      const left = el("div");
      left.append(el("div", null, sale.title), el("div", "muted", sale.store || "Store"));
      const right = el("div");
      right.append(el("div", null, money(sale.amount)), el("div", "muted", sale.at || ""));
      row.append(left, right);
      box.append(row);
    });
    best.append(el("div", "empty", "A best-seller list needs product sales. Those are not connected yet."));
  }

  function renderSocial(social) {
    const cards = document.querySelector("#social-cards");
    const page = document.querySelector("#social-page-cards");
    [cards, page].forEach((node) => {
      if (!node) return;
      node.replaceChildren();
      [
        ["YouTube subscribers", social.youtube_label],
        ["Video views", social.views_label],
        ["Social followers", social.followers_label],
      ].forEach((pair) => {
        const card = el("article", "glass");
        card.append(el("div", "muted", pair[0]), el("strong", null, pair[1]));
        if (social.source !== "none" && pair[1] !== "not connected") card.append(el("div", "muted", social.source));
        node.append(card);
      });
    });
    const list = document.querySelector("#social-accounts");
    if (!list) return;
    list.replaceChildren();
    (social.accounts || []).forEach((account) => {
      const row = el("div", "row");
      const left = el("div");
      left.append(el("div", null, account.name + (account.handle ? " " + account.handle : "")));
      left.append(el("div", "muted", "Followers " + account.followers + " · Posts " + account.posts + " · Views " + account.views));
      row.append(left, el("div", "muted", account.last_activity || "not connected"));
      list.append(row);
    });
  }

  function applyStores(payload) {
    connections = payload.connections || connections;
    platforms = payload.platforms || platforms;
    if (payload.linked_count != null && document.querySelector("#headline") && payload.products) renderHeadline(payload);
    renderStores();
    fillTiles();
  }

  function fillTiles() {
    const tiles = document.querySelector("#platform-tiles");
    if (tiles.childElementCount) return;
    platforms.forEach((platform, index) => {
      const button = el("button", null, platform.name);
      button.type = "button";
      button.setAttribute("aria-pressed", index === 0 ? "true" : "false");
      button.dataset.id = platform.id;
      button.dataset.secret = platform.secret_name || "";
      button.addEventListener("click", () => selectPlatform(button));
      tiles.append(button);
    });
    const first = tiles.querySelector("button");
    if (first) selectPlatform(first);
  }

  function selectPlatform(button) {
    document.querySelectorAll("#platform-tiles button").forEach((item) => {
      item.setAttribute("aria-pressed", item === button ? "true" : "false");
    });
    document.querySelector("#key-name").value = button.dataset.secret || "";
    document.querySelector("#add-form").dataset.platform = button.dataset.id || "";
  }

  function openModal() {
    const modal = document.querySelector("#add-modal");
    modal.hidden = false;
    modal.classList.add("is-on");
  }
  function closeModal() {
    const modal = document.querySelector("#add-modal");
    modal.hidden = true;
    modal.classList.remove("is-on");
  }
  document.querySelector("#open-add").addEventListener("click", openModal);
  document.querySelector("#open-add-2").addEventListener("click", openModal);
  document.querySelector("#close-add").addEventListener("click", closeModal);
  document.querySelector("#cancel-add").addEventListener("click", closeModal);

  document.querySelector("#add-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const error = document.querySelector("#add-error");
    error.hidden = true;
    const response = await api("/api/stores", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        platform_id: event.target.dataset.platform,
        name: document.querySelector("#store-name").value,
        url: document.querySelector("#store-url").value,
      }),
    });
    const payload = await response.json();
    if (!response.ok) {
      error.hidden = false;
      error.textContent = payload.error || "The store was not saved.";
      return;
    }
    event.target.reset();
    applyStores(payload);
    closeModal();
    load();
  });

  document.querySelector("#product-search").addEventListener("input", renderStoreDetail);

  async function ask(question) {
    const out = document.querySelector("#ask-out");
    out.textContent = "Asking…";
    const response = await api("/api/advisor/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: question, workspace: "loar" }),
    });
    const payload = await response.json();
    out.textContent = response.ok ? (payload.answer || "No answer.") : (payload.error || "The assistant could not answer.");
  }
  document.querySelector("#ask-form").addEventListener("submit", (event) => {
    event.preventDefault();
    ask(document.querySelector("#ask-input").value);
  });
  document.querySelectorAll("[data-ask]").forEach((button) => {
    button.addEventListener("click", () => ask(button.getAttribute("data-ask")));
  });
  document.querySelector("#agent-copy").append(el("p", "explain", "Nothing is posted or charged without your OK."));

  const status = document.querySelector("#status");
  function setStatus(message, isError) {
    if (!status) return;
    status.replaceChildren();
    status.textContent = message;
    status.classList.toggle("is-error", Boolean(isError));
  }

  function showSignIn() {
    if (!status) return;
    status.classList.add("is-error");
    status.replaceChildren();
    status.append("This desk did not receive your Grok Build sign-in. ");
    const button = el("button", "primary", "Sign in");
    button.type = "button";
    button.addEventListener("click", () => {
      location.assign(location.origin + location.pathname);
    });
    status.append(button);
  }

  const tourSteps = [
    { page: "overview", text: "1 of 4. Overview. The sentence uses real counts. Right now that is 0 linked stores, 0 products, and sales not connected." },
    { page: "stores", text: "2 of 4. Stores. Pick a shop. The profile link and the next step to sell are on the card. No shop has a product yet." },
    { page: "overview", open: true, text: "3 of 4. Add store. The key name is read-only. Don't type a key. Save it in 1Password under that name." },
    { page: "agent", text: "4 of 4. Agent desk. Ask a question. Nothing is posted or charged without your OK." },
  ];
  let tourIndex = -1;
  const tour = document.querySelector("#tour");
  function renderTour() {
    const step = tourSteps[tourIndex];
    if (!step) {
      tour.hidden = true;
      document.body.classList.remove("tour-on");
      closeModal();
      return;
    }
    tour.hidden = false;
    document.body.classList.add("tour-on");
    show(step.page);
    if (step.open) openModal();
    else closeModal();
    document.querySelector("#tour-step").textContent = step.text;
    document.querySelector("#tour-next").textContent = tourIndex === tourSteps.length - 1 ? "Done" : "Next";
  }
  function startTour() {
    tourIndex = 0;
    renderTour();
  }
  document.querySelector("#start-tour").addEventListener("click", startTour);
  document.querySelector("#tour-next").addEventListener("click", () => {
    tourIndex += 1;
    renderTour();
  });
  document.querySelector("#tour-skip").addEventListener("click", () => {
    tourIndex = tourSteps.length;
    renderTour();
  });

  async function load() {
    setStatus("Loading the desk…");
    let overview;
    let stores;
    let commerce;
    try {
      [overview, stores, commerce] = await Promise.all([
        api("/api/overview"),
        api("/api/stores"),
        api("/api/commerce"),
      ]);
    } catch (error) {
      setStatus("The desk could not load. Refresh the page.", true);
      return;
    }
    if (!overview.ok || !stores.ok) {
      showSignIn();
    } else {
      setStatus("");
    }
    if (overview.ok) {
      const payload = await overview.json();
      renderHeadline(payload);
      renderSales(payload);
      renderSocial(payload.social || {});
    }
    if (stores.ok) applyStores(await stores.json());
    if (commerce.ok) {
      const payload = await commerce.json();
      drafts = (payload.products || []).map((product) => ({
        title: product.title,
        price: product.variants && product.variants[0] ? product.variants[0].price : null,
      }));
      const all = document.querySelector("#all-products");
      all.replaceChildren();
      if (!drafts.length) {
        all.append(el("div", "empty", "No products are connected yet."));
      } else {
        const table = document.createElement("table");
        const head = document.createElement("tr");
        ["Product", "Price", "Status", "Sales", "Earned"].forEach((label, index) => head.append(el("th", index > 2 ? "num" : "", label)));
        table.append(head);
        drafts.forEach((item) => {
          const row = document.createElement("tr");
          row.append(el("td", null, item.title), el("td", "num", money(item.price)), el("td", null, "Draft"), el("td", "num", "not connected"), el("td", "num", "not connected"));
          table.append(row);
        });
        all.append(table);
      }
      renderStoreDetail();
    }
  }

  const params = new URLSearchParams(location.search);
  const start = (location.hash || "").replace("#", "");
  load().then(() => {
    if (params.get("tour") === "1") startTour();
    else if (start === "add") openModal();
    else if (document.getElementById(start)) show(start);
  });
})();
