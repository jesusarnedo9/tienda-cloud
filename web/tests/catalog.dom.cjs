"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { JSDOM } = require("jsdom");

const base = process.env.WEB_BASE_URL || "http://127.0.0.1:8080";
const normalize = value => value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const baseline = fetch(`${base}/api/products?limit=100`).then(response => {
  assert.equal(response.status, 200);
  return response.json();
});

async function waitFor(condition) {
  const deadline = Date.now() + 5000;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error("La interfaz no alcanzo el estado esperado");
    await new Promise(resolve => setTimeout(resolve, 15));
  }
}

async function page(t, intercept) {
  const [html, script] = await Promise.all([
    fetch(base).then(response => response.text()),
    fetch(`${base}/app.js`).then(response => response.text()),
  ]);
  const dom = new JSDOM(html, { url: base, runScripts: "outside-only" });
  t.after(() => dom.window.close());
  const window = dom.window;
  const calls = [];
  window.AbortController = AbortController;
  window.AbortSignal = AbortSignal;
  window.fetch = async (path, options) => {
    const url = new URL(path, base).href;
    calls.push(url);
    const response = intercept ? await intercept(url, options) : undefined;
    return response === undefined ? fetch(url, options) : response;
  };
  // JSDOM no implementa los dialogos nativos: solo simulamos apertura y cierre.
  // Estas pruebas verifican datos y controles; no sustituyen la revision visual.
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () {
    this.open = false;
    this.dispatchEvent(new window.Event("close"));
  };
  window.eval(script);
  await waitFor(() => window.document.querySelector("#product-grid").getAttribute("aria-busy") === "false");
  return { window, document: window.document, calls };
}

function input(page, value) {
  const search = page.document.querySelector("#search");
  search.value = value;
  search.dispatchEvent(new page.window.Event("input", { bubbles: true }));
}
const names = document => Array.from(document.querySelectorAll(".product-name"), item => item.textContent);

test("muestra los productos reales de la API a traves de Nginx", async t => {
  const current = await page(t);
  const expected = await baseline;
  assert.ok(expected.length > 0);
  assert.deepEqual(names(current.document), expected.map(product => product.name));
  assert.equal(current.document.querySelector("#error-state").hidden, true);
});

test("busca sin distinguir mayusculas o acentos", async t => {
  const current = await page(t);
  input(current, "MECÁNICO");
  const expected = (await baseline).filter(product => normalize(`${product.name} ${product.sku} ${product.description}`).includes("mecanico"));
  assert.ok(expected.length > 0);
  assert.deepEqual(names(current.document), expected.map(product => product.name));
});

test("una busqueda sin coincidencias se puede limpiar", async t => {
  const current = await page(t);
  input(current, "producto-que-no-existe");
  assert.equal(names(current.document).length, 0);
  assert.equal(current.document.querySelector("#empty-state").hidden, false);
  current.document.querySelector("#clear-search").click();
  assert.equal(current.document.querySelector("#search").value, "");
  assert.equal(names(current.document).length, (await baseline).length);
});

test("ordena los productos por precio ascendente y descendente", async t => {
  const current = await page(t);
  const select = current.document.querySelector("#sort");
  for (const [value, sign] of [["price-asc", 1], ["price-desc", -1]]) {
    select.value = value;
    select.dispatchEvent(new current.window.Event("change", { bubbles: true }));
    const expected = [...await baseline].sort((a, b) => sign * (Number(a.price) - Number(b.price)));
    assert.deepEqual(names(current.document), expected.map(product => product.name));
  }
});

test("el detalle vuelve a consultar el producto por su ID", async t => {
  const current = await page(t);
  const expected = (await baseline)[0];
  current.document.querySelector(".detail-button").click();
  await waitFor(() => !current.document.querySelector("#detail-content").hidden);
  assert.equal(current.document.querySelector("#product-dialog").open, true);
  assert.equal(current.document.querySelector("#detail-title").textContent, expected.name);
  assert.equal(current.document.querySelector("#detail-sku").textContent, expected.sku);
  assert.ok(current.calls.some(url => new URL(url).pathname === `/api/products/${expected.id}`));
  current.document.querySelector("#close-dialog").click();
  assert.equal(current.document.querySelector("#product-dialog").open, false);
  assert.equal(current.document.body.classList.contains("dialog-open"), false);
});

test("un error de conexion muestra reintento y permite recuperar el catalogo", async t => {
  let unavailable = true;
  const current = await page(t, url => {
    if (unavailable && new URL(url).pathname === "/api/products") throw new TypeError("conexion simulada");
  });
  assert.equal(current.document.querySelector("#error-state").hidden, false);
  assert.equal(names(current.document).length, 0);
  unavailable = false;
  current.document.querySelector("#retry").click();
  await waitFor(() => names(current.document).length > 0);
  assert.equal(current.document.querySelector("#error-state").hidden, true);
});

test("un error HTTP del detalle puede recuperarse con reintento", async t => {
  let unavailable = true;
  const current = await page(t, url => {
    if (unavailable && /^\/api\/products\/\d+$/.test(new URL(url).pathname)) return new Response("Unavailable", { status: 502 });
  });
  current.document.querySelector(".detail-button").click();
  await waitFor(() => !current.document.querySelector("#detail-error").hidden);
  unavailable = false;
  current.document.querySelector("#retry-detail").click();
  await waitFor(() => !current.document.querySelector("#detail-content").hidden);
  assert.equal(current.document.querySelector("#detail-error").hidden, true);
});

test("los nombres recibidos se muestran como texto y no como HTML", async t => {
  const source = await baseline;
  const name = '<img src=x onerror="alert(1)">';
  const current = await page(t, url => {
    if (new URL(url).pathname === "/api/products") return Response.json([{ ...source[0], name }]);
  });
  assert.equal(current.document.querySelector(".product-name").textContent, name);
  assert.equal(current.document.querySelector(".product-name img"), null);
});

test("una respuesta vacia de la API no se convierte en datos inventados", async t => {
  const current = await page(t, url => {
    if (new URL(url).pathname === "/api/products") return Response.json([]);
  });
  assert.equal(names(current.document).length, 0);
  assert.equal(current.document.querySelector("#empty-state").hidden, false);
  assert.equal(current.document.querySelector("#error-state").hidden, true);
});
