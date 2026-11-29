"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { JSDOM } = require("jsdom");
const base = process.env.WEB_BASE_URL;

async function waitFor(condition) {
  const deadline = Date.now() + 12000;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error("El pedido no alcanzo el estado esperado");
    await new Promise(resolve => setTimeout(resolve, 20));
  }
}

test("carrito, Nginx, API de pedidos y PostgreSQL completan un pedido real aislado", async t => {
  assert.equal(process.env.E2E_ALLOW_WRITES, "isolated", "Usar compose.e2e.yaml sobre un proyecto descartable");
  assert.ok(base);
  const [html, app, cart, before] = await Promise.all([
    fetch(base).then(response => response.text()),
    fetch(`${base}/app.js`).then(response => response.text()),
    fetch(`${base}/cart.js`).then(response => response.text()),
    fetch(`${base}/api/products?limit=100`).then(response => response.json()),
  ]);
  const product = before[0];
  assert.ok(product.stock > 1);
  const dom = new JSDOM(html, { url: base, runScripts: "outside-only" });
  t.after(() => dom.window.close());
  const window = dom.window;
  window.AbortController = AbortController; window.AbortSignal = AbortSignal;
  Object.defineProperty(window.crypto, "randomUUID", { value: randomUUID });
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  const submitted = [];
  window.fetch = async (path, options = {}) => {
    if (options.method === "POST") submitted.push(options);
    return fetch(new URL(path, base), options);
  };
  window.eval(app); window.eval(cart);
  const document = window.document;
  await waitFor(() => document.querySelector("#product-grid").getAttribute("aria-busy") === "false");
  document.querySelector(".add-button").click();
  document.querySelector("#cart-open").click();
  document.querySelector("#checkout").click();
  await waitFor(() => !document.querySelector("#order-confirmation").hidden);
  const orderId = document.querySelector("#order-id").textContent;
  const receipt = await fetch(`${base}/api/orders/${orderId}`).then(response => response.json());
  assert.equal(receipt.id, orderId);
  assert.equal(receipt.items[0].product_id, product.id);
  assert.equal(receipt.items[0].quantity, 1);
  assert.equal(receipt.items[0].unit_price, product.price);
  assert.equal(receipt.total, product.price);
  assert.equal(document.querySelector("#cart-count").textContent, "0");
  const after = await fetch(`${base}/api/products/${product.id}`).then(response => response.json());
  assert.equal(after.stock, product.stock - 1);
  assert.equal(submitted.length, 1);
  const replay = await fetch(`${base}/api/orders`, { method: "POST", headers: submitted[0].headers, body: submitted[0].body });
  assert.equal(replay.status, 200);
  assert.equal((await replay.json()).id, orderId);
  const unchanged = await fetch(`${base}/api/products/${product.id}`).then(response => response.json());
  assert.equal(unchanged.stock, after.stock);
  console.log("Pedido guardado, stock descontado una vez y reintento recuperado por HTTP.");
});
