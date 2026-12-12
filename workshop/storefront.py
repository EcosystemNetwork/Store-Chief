"""Write a self-contained static store. Every catalog string is escaped."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

_RUN = re.compile(r"^[a-f0-9]{16,64}$")
_ID = re.compile(r"^\d{1,8}$")
_TEMPLATE = Path(__file__).resolve().parent / "templates"
_FONTS = "https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,560;9..144,640&family=Outfit:wght@400;500;600&display=swap"
_LOAR_FONTS = "https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600&family=Fraunces:opsz,wght@9..144,560;9..144,640&display=swap"


def esc(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def money(value: float) -> str:
    return f"${float(value):,.2f}"


def _prefix(depth: int) -> str:
    return "../" * depth


def _chrome(title: str, prefix: str, run_id: str, body: str, brand: dict | None = None) -> str:
    cart_key = f"store-chief-{run_id}" if _RUN.fullmatch(run_id or "") else "store-chief-preview"
    fonts = _LOAR_FONTS if brand else _FONTS
    extra_css = f'<link rel="stylesheet" href="{prefix}loar.css">' if brand else ""
    if brand:
        mark = (
            f'<a class="mark" href="{prefix}index.html">'
            f'<img class="logo" src="{prefix}brand/logo.png" alt="{esc(brand.get("name") or "LOAR")}">'
            f"</a>"
        )
        foot = "Draft preview. Nothing has been posted. Payout and tax details are still missing, so nothing can sell."
    else:
        mark = f'<a class="mark" href="{prefix}index.html">Workshop rack</a>'
        foot = "Prices on this rack already clear a 30% margin floor. Checkout stays in this browser until a live store is connected."
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{esc(title)}</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect fill='%23f6f1e8' width='32' height='32'/%3E%3Ccircle cx='16' cy='16' r='6' fill='%23c24d2c'/%3E%3C/svg%3E">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="stylesheet" href="{fonts}">
  <link rel="stylesheet" href="{prefix}styles.css">
  {extra_css}
</head>
<body data-cart-key="{esc(cart_key)}">
  <header class="mast">
    {mark}
    <nav>
      <a href="{prefix}orders.html">Order desk</a>
      <a class="cart-link" href="{prefix}cart.html">Cart <span data-cart-count>0</span></a>
    </nav>
  </header>
  {body}
  <footer class="site-foot">{foot}</footer>
  <script src="{prefix}store.js"></script>
</body>
</html>
"""


def _safe_image(image: object, prefix: str) -> str:
    text = str(image or "")
    if text.startswith("https://") and not any(ch in text for ch in ' "\'<>'):
        return text
    if text.startswith("brand/") and ".." not in text and "\\" not in text and "/" not in text[6:]:
        return prefix + text
    return ""


def _photo(product: dict, prefix: str = "") -> str:
    initial = esc((product.get("title") or "?")[:1].upper())
    src = _safe_image(product.get("image"), prefix)
    img = ""
    if src:
        img = f'<img src="{esc(src)}" alt="" onerror="this.remove()" referrerpolicy="no-referrer">'
    return f'<div class="photo"><span class="mono">{initial}</span>{img}</div>'


def _price_html(product: dict) -> str:
    final = float(product["final_price"])
    listed = float(product.get("list_price") or product.get("price") or final)
    was = f'<span class="was">{esc(money(listed))}</span>' if listed > final + 0.009 else ""
    return f'<p class="price"><strong>{esc(money(final))}</strong>{was}</p>'


def render_index(run_id: str, headline: str, subhead: str, products: list[dict], brand: dict | None = None) -> str:
    cards = []
    for product in products:
        pid = str(product["id"])
        cards.append(
            f"""<article class="card">
              {_photo(product)}
              <p class="kicker">{esc(product.get("category") or "")}</p>
              <h2><a href="products/p-{esc(pid)}.html">{esc(product.get("title") or "")}</a></h2>
              <p class="blurb">{esc(product.get("blurb") or "")}</p>
              {_price_html(product)}
              <button type="button" data-add="{esc(pid)}" data-title="{esc(product.get("title") or "")}" data-price="{esc(product['final_price'])}">Add to cart</button>
            </article>"""
        )
    eyebrow = "Draft listing" if brand else "Workshop catalog"
    flag = '<p class="draft-flag">Draft. Nothing has been posted.</p>' if brand else ""
    body = f"""<section class="hero">
      <p class="eyebrow">{eyebrow}</p>
      {flag}
      <h1>{esc(headline)}</h1>
      <p class="dek">{esc(subhead)}</p>
    </section>
    <section class="grid">{''.join(cards)}</section>"""
    return _chrome(headline, "", run_id, body, brand)


def render_product(run_id: str, product: dict, brand: dict | None = None) -> str:
    body = f"""<article class="product">
      {_photo(product, "../")}
      <div>
        <a class="back" href="../index.html">Back to the rack</a>
        <p class="kicker">{esc(product.get("category") or "")}</p>
        <h1>{esc(product.get("title") or "")}</h1>
        {_price_html(product)}
        <p class="dek">{esc(product.get("description") or "")}</p>
        <p><button type="button" data-add="{esc(product['id'])}" data-title="{esc(product.get('title') or '')}" data-price="{esc(product['final_price'])}">Add to cart</button></p>
      </div>
    </article>"""
    return _chrome(str(product.get("title") or "Product"), "../", run_id, body, brand)


def render_cart(run_id: str, brand: dict | None = None) -> str:
    body = """<section class="wrap">
      <p class="eyebrow">Cart</p>
      <h1>Your rack</h1>
    </section>
    <section class="cart-block">
      <p data-cart-empty>Nothing here yet.</p>
      <div data-cart-summary hidden>
        <ul class="cart-lines" data-cart-lines></ul>
        <p class="subtotal" data-subtotal></p>
        <button type="button" data-checkout>Save this cart</button>
        <p class="note" data-checkout-note hidden></p>
      </div>
    </section>"""
    return _chrome("Cart", "", run_id, body, brand)


def render_orders(run_id: str, order: dict, checklist: list[dict], brand: dict | None = None) -> str:
    steps = "".join(
        f'<li data-state="{esc(step.get("state") or "wait")}">{esc(step.get("label") or "")}</li>'
        for step in order.get("steps") or []
    )
    line = order.get("line")
    line_html = ""
    if line:
        line_html = f"<p><strong>{esc(line.get('title') or '')}</strong> · qty {esc(line.get('qty') or 1)} · {esc(money(float(line.get('price') or 0)))}</p>"
    checks = "".join(
        f"<li><span>{esc(item.get('label') or '')}</span><span class=\"{'ready' if item.get('ready') else 'wait'}\">{'Ready' if item.get('ready') else 'Not yet'}</span></li>"
        for item in checklist
    )
    body = f"""<section class="wrap">
      <p class="eyebrow">Ops</p>
      <h1>Order desk</h1>
      <p class="dek">{esc(order.get("disclaimer") or "")}</p>
    </section>
    <section class="desk">
      <p class="kicker">{esc(order.get("id") or "WO-1001")} · {esc(order.get("status") or "")}</p>
      <ol class="steps">{steps}</ol>
      {line_html}
      <h2>Launch checklist</h2>
      <ul class="check">{checks}</ul>
    </section>"""
    return _chrome("Order desk", "", run_id, body, brand)


def _safe_products(products: list[dict]) -> list[dict]:
    safe = []
    for product in products:
        if not _ID.fullmatch(str(product.get("id") or "")):
            continue
        if product.get("final_price") is None:
            continue
        safe.append(product)
    return safe


def _install_brand(dest: Path, brand: dict | None) -> None:
    if not brand:
        return
    from workshop.stores import brand_dir

    folder = dest / "brand"
    folder.mkdir(exist_ok=True)
    for name in ("avatar.png", "banner.png", "logo.png"):
        source = brand_dir() / name
        if source.is_file():
            (folder / name).write_bytes(source.read_bytes())
    (dest / "loar.css").write_text((_TEMPLATE / "loar.css").read_text(encoding="utf-8"), encoding="utf-8")


def write_shop(dest: Path, *, run_id: str, headline: str, subhead: str, products: list[dict], brand: dict | None = None) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "styles.css").write_text((_TEMPLATE / "store.css").read_text(encoding="utf-8"), encoding="utf-8")
    (dest / "store.js").write_text((_TEMPLATE / "store.js").read_text(encoding="utf-8"), encoding="utf-8")
    _install_brand(dest, brand)
    chosen = _safe_products(products)
    (dest / "index.html").write_text(render_index(run_id, headline, subhead, chosen, brand), encoding="utf-8")
    (dest / "cart.html").write_text(render_cart(run_id, brand), encoding="utf-8")
    folder = dest / "products"
    folder.mkdir(exist_ok=True)
    for product in chosen:
        (folder / f"p-{product['id']}.html").write_text(render_product(run_id, product, brand), encoding="utf-8")
    return 2 + len(chosen)


def write_ops(dest: Path, *, run_id: str, order: dict, checklist: list[dict], brand: dict | None = None) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "orders.html").write_text(render_orders(run_id, order, checklist, brand), encoding="utf-8")
    (dest / "checklist.json").write_text(json.dumps(checklist, indent=2), encoding="utf-8")
