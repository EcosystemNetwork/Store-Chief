"""Hosted LOAR storefront. Draft products, test checkout, no external post."""

from __future__ import annotations

import html

from workshop.commerce import get_order, snapshot


def esc(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def money(value: float) -> str:
    return f"${float(value):,.2f}"


def _page(title: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{esc(title)}</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect fill='%231A1610' width='32' height='32'/%3E%3Ccircle cx='16' cy='16' r='12' fill='%236C6FBE'/%3E%3C/svg%3E">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600&family=Fraunces:opsz,wght@9..144,560;9..144,640&display=swap">
  <link rel="stylesheet" href="/shop/theme.css">
</head>
<body>
  <header class="mast">
    <a class="mark" href="/shop"><img src="/brand/logo.png" alt="LOAR"></a>
    <nav>
      <a href="/">Desk</a>
      <a href="/shop/checkout">Cart <span data-cart-count>0</span></a>
    </nav>
  </header>
  {body}
  <footer>Draft shop on Store Chief. Demo checkout does not charge a card. Nothing is posted to another marketplace.</footer>
  <script src="/shop/shop.js"></script>
</body>
</html>
"""


def render_shop() -> str:
    data = snapshot()
    cards = []
    for product in data["products"]:
        options = []
        for variant in product["variants"]:
            options.append(
                f'<option value="{esc(variant["id"])}">{esc(variant["title"])} · {esc(money(variant["price"]))} · {esc(variant["inventory"])} left</option>'
            )
        cards.append(
            f"""<article class="card">
              <img src="{esc(product["image"])}" alt="">
              <p class="flag">Draft</p>
              <h2>{esc(product["title"])}</h2>
              <p>{esc(product["description"])}</p>
              <label>Variant <select data-variant>{''.join(options)}</select></label>
              <button type="button" data-add>Add to cart</button>
            </article>"""
        )
    body = f"""<section class="hero">
      <p class="eyebrow">loar.fun · home store</p>
      <h1>Create cinematic universes with AI. Own them on-chain.</h1>
      <p>3D printable models, game assets, and minis from LOAR story worlds. These are drafts. Payout and tax details are still missing, so nothing is for sale outside this test checkout.</p>
    </section>
    <section class="grid">{''.join(cards)}</section>"""
    return _page("LOAR shop", body)


def render_checkout() -> str:
    body = """<section class="hero">
      <p class="eyebrow">Test checkout</p>
      <h1>No card is charged</h1>
      <p>Demo mode records the order on the desk and issues an expiring download. Stripe is not called.</p>
    </section>
    <section class="checkout">
      <div data-lines></div>
      <form id="checkout">
        <label>Name <input name="name" required maxlength="80" autocomplete="name"></label>
        <label>Email <input name="email" type="email" required maxlength="120" autocomplete="email"></label>
        <label>Discount <input name="discount" maxlength="20" placeholder="LOAR10"></label>
        <button type="submit">Place test order</button>
        <p class="error" data-error hidden></p>
      </form>
    </section>"""
    return _page("Checkout", body)


def render_order(order_id: str) -> str:
    order = get_order(order_id)
    if order is None:
        return _page("Order", "<section class='hero'><h1>Order not found</h1></section>")
    lines = "".join(
        f"<li>{esc(line['title'])} ({esc(line['variant'])}) × {esc(line['qty'])} · {esc(money(line['line_total']))}</li>"
        for line in order["lines"]
    )
    links = "".join(
        f'<li><a href="{esc(item["path"])}">{esc(item["title"])}</a></li>' for item in order.get("downloads") or []
    )
    if order["status"] == "refunded":
        links = "<li>Downloads were revoked with the refund.</li>"
    body = f"""<section class="hero">
      <p class="eyebrow">{esc(order["status"])}</p>
      <h1>{esc(order["id"])}</h1>
      <p>Demo payment. Charged: no. Total {esc(money(order["total"]))}.</p>
      <ul>{lines}</ul>
      <h2>Downloads</h2>
      <ul>{links}</ul>
    </section>"""
    return _page(order["id"], body)


THEME = """
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body { margin: 0; background: #1A1610; color: #E3ECFF; font-family: "DM Sans", sans-serif; }
a { color: #E3ECFF; }
img { max-width: 100%; display: block; }
.mast { display: flex; justify-content: space-between; align-items: center; padding: 18px 7vw; border-bottom: 1px solid rgba(227,236,255,.16); }
.mark img { height: 36px; }
.mast nav { display: flex; gap: 16px; }
.hero, .checkout { padding: 28px 7vw; }
h1 { font-family: Fraunces, serif; font-size: clamp(36px, 6vw, 64px); line-height: .95; letter-spacing: -.03em; margin: 0 0 12px; }
.eyebrow { letter-spacing: .16em; text-transform: uppercase; color: #6C6FBE; font-size: 12px; font-weight: 700; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 16px; padding: 0 7vw 48px; }
.card { background: #302C4F; border-radius: 18px; padding: 12px; display: flex; flex-direction: column; gap: 8px; }
.card img { background: #241f38; border-radius: 12px; height: 180px; object-fit: contain; }
.flag { margin: 0; color: #1A1610; background: #6C6FBE; display: inline-block; border-radius: 999px; padding: 2px 8px; font-size: 12px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; }
button, input, select { font: inherit; }
button { background: #6C6FBE; color: #1A1610; border: 0; border-radius: 999px; padding: 10px 14px; font-weight: 700; cursor: pointer; }
label { display: grid; gap: 6px; margin: 8px 0; }
input, select { background: #1A1610; color: #E3ECFF; border: 1px solid rgba(227,236,255,.3); border-radius: 10px; padding: 8px; }
.error { color: #ffb4a2; }
footer { padding: 18px 7vw 32px; color: #b7c0de; font-size: 14px; }
"""

SHOP_JS = r"""
(function () {
  const key = "loar-shop-cart";
  function read() {
    try {
      const parsed = JSON.parse(localStorage.getItem(key) || "[]");
      return Array.isArray(parsed) ? parsed.filter((item) => item && typeof item.variant_id === "string") : [];
    } catch (error) {
      return [];
    }
  }
  function write(items) {
    localStorage.setItem(key, JSON.stringify(items));
    const count = items.reduce((sum, item) => sum + (Number(item.qty) || 0), 0);
    document.querySelectorAll("[data-cart-count]").forEach((node) => { node.textContent = String(count); });
  }
  document.querySelectorAll("[data-add]").forEach((button) => {
    button.addEventListener("click", () => {
      const card = button.closest("article");
      const select = card.querySelector("[data-variant]");
      const variant = select.value;
      const title = card.querySelector("h2").textContent || "Draft";
      const option = select.selectedOptions[0].textContent || "";
      const items = read();
      const found = items.find((item) => item.variant_id === variant);
      if (found) found.qty = Math.min(9, (found.qty || 1) + 1);
      else items.push({ variant_id: variant, title: title, label: option, qty: 1 });
      write(items);
      button.textContent = "Added";
    });
  });
  const lines = document.querySelector("[data-lines]");
  if (lines) {
    const items = read();
    if (!items.length) lines.textContent = "The cart is empty.";
    else items.forEach((item) => {
      const row = document.createElement("p");
      row.textContent = item.title + " · " + item.label + " · qty " + item.qty;
      lines.append(row);
    });
  }
  const form = document.querySelector("#checkout");
  if (form) {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const error = form.querySelector("[data-error]");
      error.hidden = true;
      const data = new FormData(form);
      try {
        const response = await fetch("/api/checkout", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name: data.get("name"),
            email: data.get("email"),
            discount: data.get("discount") || "",
            lines: read().map((item) => ({ variant_id: item.variant_id, qty: item.qty }))
          })
        });
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.error || "Checkout failed");
        write([]);
        window.location.href = "/shop/order/" + payload.order.id;
      } catch (err) {
        error.hidden = false;
        error.textContent = err.message || "Checkout failed";
      }
    });
  }
  write(read());
})();
"""
