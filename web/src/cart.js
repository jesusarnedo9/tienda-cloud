"use strict";

(() => {
  const STORAGE_KEY = "tienda-cloud.cart.v1";
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const dialog = document.querySelector("#cart-dialog");
  const list = document.querySelector("#cart-items");
  const message = document.querySelector("#checkout-message");
  const checkout = document.querySelector("#checkout");
  let catalog = new Map();
  let submitting = false;
  let receipt = null;
  let toastTimer;

  const validQuantity = value => Number.isInteger(value) && value >= 1 && value <= 99;
  const validId = value => Number.isInteger(value) && value >= 1 && value <= 2147483647;
  function readState() {
    const empty = { version: 1, items: [], pending: null, lastOrder: null };
    try {
      const stored = JSON.parse(localStorage.getItem(STORAGE_KEY));
      if (!stored || stored.version !== 1 || !Array.isArray(stored.items)) return empty;
      if (stored.items.length > 20 || !stored.items.every(item => validId(item.id) && validQuantity(item.quantity))) return empty;
      if (new Set(stored.items.map(item => item.id)).size !== stored.items.length) return empty;
      const result = { ...empty, items: stored.items.map(item => ({ id: item.id, quantity: item.quantity })) };
      if (typeof stored.lastOrder === "string" && uuid.test(stored.lastOrder)) result.lastOrder = stored.lastOrder;
      const pending = stored.pending;
      if (pending && typeof pending.key === "string" && uuid.test(pending.key) &&
          Array.isArray(pending.items) && pending.items.length >= 1 && pending.items.length <= 20 &&
          pending.items.every(item => validId(item.product_id) && validQuantity(item.quantity)) &&
          new Set(pending.items.map(item => item.product_id)).size === pending.items.length) {
        result.pending = { key: pending.key, items: pending.items.map(item => ({ product_id: item.product_id, quantity: item.quantity })) };
        result.items = result.pending.items.map(item => ({ id: item.product_id, quantity: item.quantity }));
      }
      return result;
    } catch { return empty; }
  }
  let state = readState();

  function persist() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); return true; }
    catch { return false; }
  }
  function showMessage(text) { message.textContent = text; message.hidden = !text; }
  function toast(text) {
    const target = document.querySelector("#cart-toast");
    clearTimeout(toastTimer);
    target.textContent = text;
    if (document.querySelector("#product-dialog").open) document.querySelector("#detail-cart-feedback").textContent = text;
    target.hidden = false;
    toastTimer = setTimeout(() => { target.hidden = true; }, 3500);
  }
  function amount(cents, currency) {
    return new Intl.NumberFormat("es-AR", { style: "currency", currency }).format(Number(cents) / 100);
  }
  function cents(price) {
    const [integer, fraction = ""] = price.split(".");
    return BigInt(integer) * 100n + BigInt(fraction.padEnd(2, "0"));
  }
  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function button(text, label, handler, disabled) {
    const node = element("button", "quantity-button", text);
    node.type = "button";
    node.setAttribute("aria-label", label);
    node.disabled = disabled;
    node.addEventListener("click", handler);
    return node;
  }
  function renderReceipt(order) {
    document.querySelector("#order-id").textContent = order.id;
    document.querySelector("#order-total").textContent = amount(cents(order.total), order.currency);
    const lines = order.items.map(item => {
      const row = element("li");
      row.append(element("span", "", `${item.quantity} × ${item.name}`), element("strong", "", amount(cents(item.subtotal), order.currency)));
      return row;
    });
    document.querySelector("#order-lines").replaceChildren(...lines);
  }
  function render() {
    const focusedId = document.activeElement?.id;
    const locked = submitting || Boolean(state.pending);
    const units = state.items.reduce((total, item) => total + item.quantity, 0);
    document.querySelector("#cart-count").textContent = String(units);
    document.querySelector("#cart-open").setAttribute("aria-label", `Abrir carrito, ${units} unidades`);
    const showReceipt = Boolean(receipt);
    document.querySelector("#cart-empty").hidden = state.items.length > 0 || showReceipt;
    document.querySelector("#cart-content").hidden = state.items.length === 0 || showReceipt;
    document.querySelector("#order-confirmation").hidden = !showReceipt;
    document.querySelector("#last-order").hidden = !state.lastOrder || showReceipt;
    if (showReceipt) renderReceipt(receipt);
    document.querySelector("#order-continue").textContent = state.items.length ? "Volver al carrito" : "Seguir explorando";
    let total = 0n;
    const currencies = new Set();
    let valid = state.items.length > 0;
    let complete = true;
    const fragment = document.createDocumentFragment();
    for (const item of state.items) {
      const product = catalog.get(item.id);
      const name = product?.name ?? "Producto no disponible";
      if (!product || product.stock < item.quantity) valid = false;
      if (!product) complete = false;
      const row = element("li", "cart-line");
      const image = element("img", "cart-line-image");
      image.width = 65; image.height = 65; image.alt = "";
      const visuals = { "TEC-001": "keyboard", "TEC-002": "mouse", "TEC-003": "headphones", "TEC-004": "hub", "TEC-005": "stand" };
      image.src = `/assets/${visuals[product?.sku] ?? "cloud"}.svg`;
      const info = element("div");
      info.append(element("h3", "", name));
      if (product) {
        currencies.add(product.currency);
        total += cents(product.price) * BigInt(item.quantity);
        info.append(element("p", "cart-line-price", `${amount(cents(product.price), product.currency)} por unidad`));
        if (product.stock < item.quantity) info.append(element("p", "cart-line-warning", `Quedan ${product.stock} unidades. Ajustá la cantidad.`));
      }
      const remove = element("button", "remove-button", "Quitar");
      remove.type = "button"; remove.disabled = locked;
      remove.setAttribute("aria-label", `Quitar ${name} del carrito`);
      remove.addEventListener("click", () => change(item.id, 0));
      info.append(remove);
      const actions = element("div", "cart-line-actions");
      actions.append(element("p", "cart-line-subtotal", product ? amount(cents(product.price) * BigInt(item.quantity), product.currency) : "—"));
      const controls = element("div", "cart-line-controls");
      const minus = button("−", `Disminuir cantidad de ${name}`, () => change(item.id, item.quantity - 1), locked || item.quantity <= 1);
      minus.id = `cart-minus-${item.id}`;
      const plus = button("+", `Aumentar cantidad de ${name}`, () => change(item.id, item.quantity + 1), locked || !product || item.quantity >= Math.min(99, product.stock));
      plus.id = `cart-plus-${item.id}`;
      controls.append(minus, element("output", "cart-quantity", String(item.quantity)), plus);
      actions.append(controls);
      row.append(image, info, actions);
      fragment.append(row);
    }
    list.replaceChildren(fragment);
    if (currencies.size !== 1) valid = false;
    document.querySelector("#cart-total").textContent = currencies.size === 1 && complete ? amount(total, [...currencies][0]) : "—";
    checkout.disabled = submitting || (!state.pending && !valid);
    checkout.textContent = submitting ? "Registrando pedido…" : state.pending ? "Reintentar el mismo pedido" : "Crear pedido de prueba";
    document.querySelector("#cart-clear").disabled = locked;
    dialog.setAttribute("aria-busy", String(submitting));
    if (state.pending && !submitting && message.hidden) showMessage("Tenés una solicitud pendiente. Reintentá para recuperar su resultado sin crear otro pedido.");
    if (focusedId) document.getElementById(focusedId)?.focus({ preventScroll: true });
  }
  function change(id, quantity) {
    if (submitting || state.pending) return;
    const product = catalog.get(id);
    if (quantity > 0 && (!product || quantity > Math.min(99, product.stock))) return;
    if (quantity === 0) state.items = state.items.filter(item => item.id !== id);
    else state.items.find(item => item.id === id).quantity = quantity;
    receipt = null;
    showMessage(""); persist(); render();
  }
  function add(product) {
    if (submitting || state.pending) { toast("Primero recuperá el resultado del pedido pendiente."); return; }
    const current = state.items.find(item => item.id === product.id);
    if ((current?.quantity ?? 0) >= Math.min(99, product.stock)) { toast("Ya agregaste todas las unidades disponibles."); return; }
    if (!current && state.items.length >= 20) { toast("Podés incluir hasta 20 productos distintos por pedido."); return; }
    catalog.set(product.id, product);
    if (current) current.quantity += 1;
    else state.items.push({ id: product.id, quantity: 1 });
    receipt = null; showMessage(""); persist(); render();
    toast(`${product.name} se agregó al carrito.`);
  }
  async function request(path, options = {}) {
    const response = await fetch(path, { ...options, cache: "no-store", headers: { "Content-Type": "application/json", ...options.headers }, signal: AbortSignal.timeout(10000) });
    let data;
    try { data = await response.json(); } catch { data = null; }
    if (!response.ok) {
      const error = new Error(data?.detail?.message ?? "No pudimos completar la solicitud. Volvé a intentar.");
      error.status = response.status;
      throw error;
    }
    if (!data || typeof data.id !== "string" || !uuid.test(data.id) || typeof data.total !== "string" ||
        !/^\d+(\.\d{1,2})?$/.test(data.total) || !/^[A-Z]{3}$/.test(data.currency) || !Array.isArray(data.items) ||
        !data.items.every(item => typeof item.name === "string" && validQuantity(item.quantity) && typeof item.subtotal === "string" && /^\d+(\.\d{1,2})?$/.test(item.subtotal))) {
      throw new Error("No pudimos verificar la respuesta del pedido.");
    }
    return data;
  }
  async function submit() {
    if (submitting || checkout.disabled) return;
    if (!state.pending) {
      state.pending = { key: crypto.randomUUID(), items: state.items.map(item => ({ product_id: item.id, quantity: item.quantity })).sort((a, b) => a.product_id - b.product_id) };
    }
    // Guardar la clave antes de enviar permite recuperar el mismo pedido tras un corte.
    if (!persist()) {
      state.pending = null;
      showMessage("El navegador no permite guardar el carrito. Habilitá el almacenamiento para crear el pedido.");
      render(); return;
    }
    submitting = true; showMessage(""); render();
    try {
      const order = await request("/api/orders", { method: "POST", headers: { "Idempotency-Key": state.pending.key }, body: JSON.stringify({ items: state.pending.items }) });
      state.items = []; state.pending = null; state.lastOrder = order.id;
      receipt = order; persist(); showMessage("");
      document.dispatchEvent(new CustomEvent("catalog:refresh"));
      if (!dialog.open) toast("Tu pedido de prueba está creado. Podés verlo en el carrito.");
    } catch (error) {
      if (error.status >= 400 && error.status < 500) {
        state.pending = null; persist();
        showMessage(error.message);
        document.dispatchEvent(new CustomEvent("catalog:refresh"));
      } else {
        showMessage("No pudimos confirmar la respuesta. Volvé a intentar: usaremos la misma solicitud para evitar duplicar el pedido.");
      }
    } finally {
      submitting = false; render();
      if (receipt && dialog.open) document.querySelector("#order-title").focus();
    }
  }
  function openCart() {
    const productDialog = document.querySelector("#product-dialog");
    if (productDialog.open) productDialog.close();
    render();
    if (!dialog.open) dialog.showModal();
    document.body.classList.add("dialog-open");
  }
  document.querySelector("#cart-open").addEventListener("click", openCart);
  document.querySelector("#cart-close").addEventListener("click", () => dialog.close());
  document.querySelector("#cart-explore").addEventListener("click", () => dialog.close());
  document.querySelector("#order-continue").addEventListener("click", () => {
    if (state.items.length) { receipt = null; render(); } else dialog.close();
  });
  document.querySelector("#cart-clear").addEventListener("click", () => {
    if (submitting || state.pending) return;
    state.items = []; receipt = null; showMessage(""); persist(); render();
  });
  checkout.addEventListener("click", submit);
  document.querySelector("#last-order").addEventListener("click", async () => {
    const button = document.querySelector("#last-order");
    button.disabled = true;
    try {
      receipt = await request(`/api/orders/${state.lastOrder}`);
      showMessage("");
      render();
    } catch { showMessage("No pudimos recuperar el último pedido. Volvé a intentar."); }
    finally { button.disabled = false; }
  });
  document.addEventListener("cart:add", event => add(event.detail));
  document.addEventListener("catalog:updated", event => { catalog = new Map(event.detail.map(product => [product.id, product])); render(); });
  window.addEventListener("storage", event => { if (event.key === STORAGE_KEY && !submitting) { state = readState(); receipt = null; render(); } });
  dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => document.body.classList.toggle("dialog-open", Boolean(document.querySelector("dialog[open]"))));
  render();
})();
