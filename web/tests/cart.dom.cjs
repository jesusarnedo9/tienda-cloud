"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { JSDOM } = require("jsdom");
const base = process.env.WEB_BASE_URL || "http://127.0.0.1:8080";
const KEY = "tienda-cloud.cart.v1";
const baseline = fetch(`${base}/api/products?limit=100`).then(response => response.json());
const orderId = "11111111-1111-4111-8111-111111111111";

async function waitFor(condition) {
  const deadline = Date.now() + 5000;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error("El carrito no alcanzo el estado esperado");
    await new Promise(resolve => setTimeout(resolve, 15));
  }
}
function orderFor(body, products) {
  const items = body.items.map(item => {
    const product = products.find(product => product.id === item.product_id);
    return { product_id: product.id, name: product.name, sku: product.sku, quantity: item.quantity, unit_price: product.price, subtotal: (Number(product.price) * item.quantity).toFixed(2) };
  });
  return { id: orderId, created_at: "2026-11-29T12:00:00Z", status: "created", currency: "ARS", total: items.reduce((sum, item) => sum + Number(item.subtotal), 0).toFixed(2), items };
}
async function page(t, options = {}) {
  const [html, app, cart, products] = await Promise.all([
    fetch(base).then(response => response.text()),
    fetch(`${base}/app.js`).then(response => response.text()),
    fetch(`${base}/cart.js`).then(response => response.text()), baseline,
  ]);
  const dom = new JSDOM(html, { url: base, runScripts: "outside-only" });
  t.after(() => dom.window.close());
  const window = dom.window;
  window.AbortController = AbortController; window.AbortSignal = AbortSignal;
  Object.defineProperty(window.crypto, "randomUUID", { value: randomUUID });
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  if (options.saved !== undefined) window.localStorage.setItem(KEY, options.saved);
  const posts = [], reads = [];
  const fake = orderFor({ items: [{ product_id: products[0].id, quantity: 1 }] }, products);
  window.fetch = async (path, settings = {}) => {
    const url = new URL(path, base);
    if (url.pathname.startsWith("/api/orders")) {
      // Nunca escribir pedidos en la tienda real desde estas pruebas del DOM.
      if (settings.method === "POST") {
        const call = { body: JSON.parse(settings.body), key: settings.headers["Idempotency-Key"] };
        posts.push(call);
        if (options.submit) return options.submit(call, posts.length, products);
        return Response.json(orderFor(call.body, products), { status: 201 });
      }
      reads.push(url.pathname);
      return Response.json(fake);
    }
    if (settings.method && settings.method !== "GET") throw new Error("Solicitud de escritura no simulada");
    if (options.catalog && url.pathname === "/api/products") return Response.json(options.catalog(products));
    return fetch(url, settings);
  };
  window.eval(app); window.eval(cart);
  await waitFor(() => window.document.querySelector("#product-grid").getAttribute("aria-busy") === "false");
  return { window, document: window.document, products, posts, reads };
}
const click = (current, selector) => current.document.querySelector(selector).click();
const saved = current => JSON.parse(current.window.localStorage.getItem(KEY));
const add = current => click(current, ".add-button");

test("agregar dos veces suma cantidades y permite quitarlas", async t => {
  const current = await page(t);
  add(current); add(current);
  assert.equal(current.document.querySelector("#cart-count").textContent, "2");
  assert.equal(saved(current).items[0].quantity, 2);
  click(current, "#cart-open");
  assert.equal(current.document.querySelector("#cart-dialog").open, true);
  click(current, ".quantity-button");
  assert.equal(current.document.querySelector(".cart-quantity").textContent, "1");
  click(current, ".remove-button");
  assert.equal(current.document.querySelector("#cart-count").textContent, "0");
  assert.equal(current.document.querySelector("#cart-empty").hidden, false);
});

test("el carrito se recupera desde almacenamiento local", async t => {
  const first = await page(t);
  add(first); add(first);
  const second = await page(t, { saved: first.window.localStorage.getItem(KEY) });
  assert.equal(second.document.querySelector("#cart-count").textContent, "2");
  assert.equal(second.document.querySelector(".cart-quantity").textContent, "2");
});

test("una cantidad invalida guardada no rompe la pagina", async t => {
  const current = await page(t, { saved: JSON.stringify({ version: 1, items: [{ id: 1, quantity: -5 }] }) });
  assert.equal(current.document.querySelector("#cart-count").textContent, "0");
  assert.equal(current.document.querySelector("#cart-empty").hidden, false);
});

test("envia solo IDs y cantidades y muestra el total respondido por el servidor", async t => {
  const current = await page(t, { submit: (call, number, products) => Response.json({ ...orderFor(call.body, products), total: "12345.67" }, { status: 201 }) });
  add(current); click(current, "#cart-open"); click(current, "#checkout");
  await waitFor(() => !current.document.querySelector("#order-confirmation").hidden);
  assert.equal(current.posts.length, 1);
  assert.deepEqual(current.posts[0].body, { items: [{ product_id: current.products[0].id, quantity: 1 }] });
  assert.match(current.posts[0].key, /^[0-9a-f-]{36}$/i);
  assert.equal(current.document.querySelector("#order-total").textContent, new Intl.NumberFormat("es-AR", { style: "currency", currency: "ARS" }).format(12345.67));
  assert.equal(current.document.querySelector("#cart-count").textContent, "0");
  assert.equal(saved(current).pending, null);
  assert.equal(saved(current).lastOrder, orderId);
});

test("dos clicks rapidos no envian dos solicitudes", async t => {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  const current = await page(t, { submit: async (call, number, products) => { await gate; return Response.json(orderFor(call.body, products), { status: 201 }); } });
  add(current); click(current, "#checkout"); click(current, "#checkout");
  await waitFor(() => current.posts.length === 1);
  assert.equal(current.document.querySelector("#checkout").disabled, true);
  release();
  await waitFor(() => !current.document.querySelector("#order-confirmation").hidden);
  assert.equal(current.posts.length, 1);
});

for (const failure of ["network", "HTTP502"]) {
  test(`reintenta con la misma clave y carrito despues de ${failure}`, async t => {
    const current = await page(t, { submit: (call, number, products) => {
      if (number === 1) {
        if (failure === "network") throw new TypeError("respuesta perdida");
        return new Response("Bad Gateway", { status: 502 });
      }
      return Response.json(orderFor(call.body, products));
    } });
    add(current); click(current, "#checkout");
    await waitFor(() => current.document.querySelector("#checkout").textContent === "Reintentar el mismo pedido");
    assert.ok(saved(current).pending);
    assert.equal(current.document.querySelector(".remove-button").disabled, true);
    const key = saved(current).pending.key;
    add(current);
    assert.equal(current.document.querySelector("#cart-count").textContent, "1");
    click(current, "#checkout");
    await waitFor(() => !current.document.querySelector("#order-confirmation").hidden);
    assert.equal(current.posts.length, 2);
    assert.equal(current.posts[0].key, key);
    assert.equal(current.posts[1].key, key);
    assert.deepEqual(current.posts[0].body, current.posts[1].body);
  });
}

test("una recarga conserva la solicitud pendiente sin enviarla automaticamente", async t => {
  const products = await baseline;
  const key = randomUUID();
  const state = { version: 1, items: [{ id: products[0].id, quantity: 1 }], pending: { key, items: [{ product_id: products[0].id, quantity: 1 }] } };
  const current = await page(t, { saved: JSON.stringify(state) });
  assert.equal(current.posts.length, 0);
  assert.equal(current.document.querySelector("#checkout").textContent, "Reintentar el mismo pedido");
  click(current, "#checkout");
  await waitFor(() => !current.document.querySelector("#order-confirmation").hidden);
  assert.equal(current.posts[0].key, key);
});

test("un conflicto de stock conserva el carrito y permite corregirlo", async t => {
  const current = await page(t, { submit: () => Response.json({ detail: { code: "insufficient_stock", message: "No hay stock suficiente." } }, { status: 409 }) });
  add(current); click(current, "#checkout");
  await waitFor(() => current.posts.length === 1 && saved(current).pending === null);
  assert.equal(current.document.querySelector("#cart-count").textContent, "1");
  assert.equal(current.document.querySelector("#order-confirmation").hidden, true);
  assert.match(current.document.querySelector("#checkout-message").textContent, /stock suficiente/);
  assert.equal(current.document.querySelector(".remove-button").disabled, false);
});

test("el navegador no permite agregar mas que el stock mostrado", async t => {
  const current = await page(t, { catalog: products => products.map((product, index) => index === 0 ? { ...product, stock: 1 } : product) });
  add(current); add(current);
  assert.equal(current.document.querySelector("#cart-count").textContent, "1");
  assert.equal(current.document.querySelector(`#cart-plus-${current.products[0].id}`).disabled, true);
});

test("no envia un pedido si no puede conservar su clave de recuperacion", async t => {
  const current = await page(t);
  add(current);
  current.window.Storage.prototype.setItem = () => { throw new Error("almacenamiento bloqueado"); };
  click(current, "#checkout");
  assert.equal(current.posts.length, 0);
  assert.match(current.document.querySelector("#checkout-message").textContent, /almacenamiento/);
});

test("recupera el ultimo pedido sin borrar un carrito nuevo", async t => {
  const current = await page(t, { saved: JSON.stringify({ version: 1, items: [], lastOrder: orderId }) });
  add(current); click(current, "#last-order");
  await waitFor(() => !current.document.querySelector("#order-confirmation").hidden);
  assert.equal(current.reads[0], `/api/orders/${orderId}`);
  assert.equal(saved(current).items.length, 1);
  click(current, "#order-continue");
  assert.equal(current.document.querySelector("#order-confirmation").hidden, true);
  assert.equal(current.document.querySelector("#cart-count").textContent, "1");
});

test("los nombres del carrito no se interpretan como HTML", async t => {
  const name = '<img src=x onerror="alert(1)">';
  const current = await page(t, { catalog: products => products.map((product, index) => index === 0 ? { ...product, name } : product) });
  add(current);
  assert.equal(current.document.querySelector(".cart-line h3").textContent, name);
  assert.equal(current.document.querySelector(".cart-line h3 img"), null);
});

test("agregar desde el detalle muestra la confirmacion dentro del dialogo", async t => {
  const current = await page(t);
  click(current, ".detail-button");
  await waitFor(() => !current.document.querySelector("#detail-content").hidden);
  click(current, "#detail-add");
  assert.equal(current.document.querySelector("#cart-count").textContent, "1");
  assert.match(current.document.querySelector("#detail-cart-feedback").textContent, /se agregó al carrito/);
});
