(function () {
  const key = document.body.dataset.cartKey || "store-chief-cart";

  function money(value) {
    return Number(value || 0).toLocaleString("en-US", { style: "currency", currency: "USD" });
  }

  function read() {
    try {
      const parsed = JSON.parse(localStorage.getItem(key) || "[]");
      if (!Array.isArray(parsed)) return [];
      return parsed.filter((item) => item && typeof item.id === "string");
    } catch (error) {
      return [];
    }
  }

  function paintCount(items) {
    const count = items.reduce((sum, item) => sum + (Number(item.qty) || 0), 0);
    document.querySelectorAll("[data-cart-count]").forEach((node) => {
      node.textContent = String(count);
    });
  }

  function paintCart(items) {
    const list = document.querySelector("[data-cart-lines]");
    if (!list) return;
    list.replaceChildren();
    const empty = document.querySelector("[data-cart-empty]");
    const summary = document.querySelector("[data-cart-summary]");
    if (!items.length) {
      if (empty) empty.hidden = false;
      if (summary) summary.hidden = true;
      return;
    }
    if (empty) empty.hidden = true;
    if (summary) summary.hidden = false;
    let subtotal = 0;
    items.forEach((item) => {
      const qty = Math.max(1, Math.min(9, Number(item.qty) || 1));
      const price = Number(item.price) || 0;
      subtotal += price * qty;
      const row = document.createElement("li");
      const title = document.createElement("span");
      title.className = "cart-title";
      title.textContent = String(item.title || "Item");
      const controls = document.createElement("div");
      controls.className = "qty";
      const minus = document.createElement("button");
      minus.type = "button";
      minus.textContent = "−";
      minus.addEventListener("click", () => change(item.id, -1));
      const count = document.createElement("span");
      count.textContent = String(qty);
      const plus = document.createElement("button");
      plus.type = "button";
      plus.textContent = "+";
      plus.addEventListener("click", () => change(item.id, 1));
      const amount = document.createElement("strong");
      amount.textContent = money(price * qty);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "texty";
      remove.textContent = "Remove";
      remove.addEventListener("click", () => change(item.id, -99));
      controls.append(minus, count, plus);
      row.append(title, controls, amount, remove);
      list.append(row);
    });
    const sub = document.querySelector("[data-subtotal]");
    if (sub) sub.textContent = money(subtotal);
  }

  function write(items) {
    localStorage.setItem(key, JSON.stringify(items));
    paintCount(items);
    paintCart(items);
  }

  function change(id, delta) {
    const next = [];
    read().forEach((item) => {
      if (item.id !== id) {
        next.push(item);
        return;
      }
      const qty = (Number(item.qty) || 1) + delta;
      if (qty > 0 && qty <= 9) next.push(Object.assign({}, item, { qty: qty }));
    });
    write(next);
  }

  document.querySelectorAll("[data-add]").forEach((button) => {
    button.addEventListener("click", () => {
      const id = button.getAttribute("data-add");
      const title = button.getAttribute("data-title") || "";
      const price = Number(button.getAttribute("data-price") || "0");
      if (!id) return;
      const items = read();
      const found = items.find((item) => item.id === id);
      if (found) found.qty = Math.min(9, (Number(found.qty) || 1) + 1);
      else items.push({ id: id, title: title, price: price, qty: 1 });
      write(items);
      button.dataset.added = "true";
      button.textContent = "Added";
    });
  });

  const checkout = document.querySelector("[data-checkout]");
  if (checkout) {
    checkout.addEventListener("click", () => {
      const note = document.querySelector("[data-checkout-note]");
      if (!note) return;
      note.hidden = false;
      note.textContent = read().length
        ? "Cart saved in this browser. LOAR checkout lives on the Store Chief shop, and demo mode does not charge a card."
        : "The cart is empty.";
    });
  }

  const current = read();
  paintCount(current);
  paintCart(current);
})();
