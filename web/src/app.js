"use strict";

const grid = document.querySelector("#product-grid");
const template = document.querySelector("#product-template");
const search = document.querySelector("#search");
const sort = document.querySelector("#sort");
const count = document.querySelector("#result-count");
const emptyState = document.querySelector("#empty-state");
const errorState = document.querySelector("#error-state");
const refresh = document.querySelector("#refresh");
const dialog = document.querySelector("#product-dialog");
const detailLoading = document.querySelector("#detail-loading");
const detailError = document.querySelector("#detail-error");
const detailContent = document.querySelector("#detail-content");

const visuals = {
  "TEC-001": { image: "keyboard", category: "Escritorio", tone: "blue" },
  "TEC-002": { image: "mouse", category: "Periféricos", tone: "mint" },
  "TEC-003": { image: "headphones", category: "Audio", tone: "lavender" },
  "TEC-004": { image: "hub", category: "Conectividad", tone: "sand" },
  "TEC-005": { image: "stand", category: "Ergonomía", tone: "peach" },
};
let products = [];
let loading = false;
let reloadRequested = false;
let detailController;
let selectedId;

function visualFor(product) {
  return visuals[product.sku] ?? { image: "cloud", category: "Catálogo", tone: "blue" };
}

function money(product) {
  return new Intl.NumberFormat("es-AR", {
    style: "currency", currency: product.currency,
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  }).format(Number(product.price));
}

function normalize(value) {
  return value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLocaleLowerCase("es");
}

function isProduct(value) {
  return value && Number.isInteger(value.id) && value.id > 0 &&
    typeof value.name === "string" && typeof value.sku === "string" &&
    typeof value.description === "string" && typeof value.price === "string" &&
    /^\d+(\.\d{1,2})?$/.test(value.price) && typeof value.currency === "string" &&
    /^[A-Z]{3}$/.test(value.currency) && Number.isInteger(value.stock) && value.stock >= 0;
}

async function requestJSON(path, externalSignal) {
  const timeout = AbortSignal.timeout(6500);
  const signal = externalSignal ? AbortSignal.any([externalSignal, timeout]) : timeout;
  const response = await fetch(path, { cache: "no-store", headers: { Accept: "application/json" }, signal });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

function renderProducts() {
  const term = normalize(search.value.trim());
  const visible = products.filter(product =>
    normalize(`${product.name} ${product.sku} ${product.description}`).includes(term)
  );
  const comparators = {
    "price-asc": (a, b) => Number(a.price) - Number(b.price),
    "price-desc": (a, b) => Number(b.price) - Number(a.price),
    name: (a, b) => a.name.localeCompare(b.name, "es"),
    recommended: (a, b) => a.id - b.id,
  };
  visible.sort(comparators[sort.value] ?? comparators.recommended);
  const fragment = document.createDocumentFragment();
  for (const product of visible) {
    const card = template.content.cloneNode(true);
    const visual = visualFor(product);
    card.querySelector(".product-image").dataset.tone = visual.tone;
    const image = card.querySelector("img");
    image.src = `/assets/${visual.image}.svg`;
    image.alt = `Ilustración de ${product.name}`;
    card.querySelector(".stock-badge").textContent = product.stock > 0 ? "Disponible" : "Agotado";
    card.querySelector(".product-category").textContent = visual.category;
    // Los datos de la API se insertan como texto, nunca como HTML.
    card.querySelector(".product-name").textContent = product.name;
    card.querySelector(".product-description").textContent = product.description;
    card.querySelector(".product-price").textContent = money(product);
    const button = card.querySelector(".detail-button");
    button.setAttribute("aria-label", `Ver detalle de ${product.name}`);
    button.addEventListener("click", () => openProduct(product.id));
    const add = card.querySelector(".add-button");
    add.disabled = product.stock < 1;
    add.textContent = product.stock > 0 ? "Agregar al carrito" : "Sin stock";
    add.setAttribute("aria-label", `Agregar ${product.name} al carrito`);
    add.addEventListener("click", () => document.dispatchEvent(new CustomEvent("cart:add", { detail: product })));
    fragment.append(card);
  }
  grid.replaceChildren(fragment);
  emptyState.hidden = visible.length !== 0;
  count.textContent = term
    ? `${visible.length} de ${products.length} productos`
    : `${products.length} ${products.length === 1 ? "producto" : "productos"} para tu espacio`;
}

function showSkeletons() {
  const fragment = document.createDocumentFragment();
  for (let i = 0; i < 3; i += 1) {
    const card = document.createElement("div");
    card.className = "product-card skeleton";
    card.setAttribute("aria-hidden", "true");
    // Esta plantilla es constante y no contiene datos recibidos de la API.
    card.innerHTML = '<div class="product-image"></div><div class="product-body"><div class="skeleton-line short"></div><div class="skeleton-line"></div><div class="skeleton-line"></div></div>';
    fragment.append(card);
  }
  grid.replaceChildren(fragment);
}

async function loadCatalog() {
  if (loading) { reloadRequested = true; return; }
  loading = true;
  refresh.disabled = true;
  grid.setAttribute("aria-busy", "true");
  emptyState.hidden = true;
  errorState.hidden = true;
  count.textContent = "Cargando productos…";
  showSkeletons();
  try {
    // El catálogo actual tiene cinco productos; la API limita cada página a 100.
    const result = await requestJSON("/api/products?limit=100");
    if (!Array.isArray(result) || !result.every(isProduct)) throw new Error("Invalid catalog");
    products = result;
    document.dispatchEvent(new CustomEvent("catalog:updated", { detail: products }));
    renderProducts();
  } catch {
    grid.replaceChildren();
    errorState.hidden = false;
    count.textContent = "Catálogo no disponible";
  } finally {
    loading = false;
    refresh.disabled = false;
    grid.setAttribute("aria-busy", "false");
    if (reloadRequested) { reloadRequested = false; loadCatalog(); }
  }
}

async function openProduct(id) {
  selectedId = id;
  document.querySelector("#detail-cart-feedback").textContent = "";
  detailController?.abort();
  const controller = new AbortController();
  detailController = controller;
  detailLoading.hidden = false;
  detailError.hidden = true;
  detailContent.hidden = true;
  dialog.setAttribute("aria-labelledby", "loading-title");
  dialog.setAttribute("aria-busy", "true");
  if (!dialog.open) dialog.showModal();
  document.body.classList.add("dialog-open");
  try {
    const product = await requestJSON(`/api/products/${id}`, controller.signal);
    if (controller.signal.aborted) return;
    if (!isProduct(product)) throw new Error("Invalid product");
    const visual = visualFor(product);
    const image = document.querySelector("#detail-image");
    image.src = `/assets/${visual.image}.svg`;
    image.alt = `Ilustración de ${product.name}`;
    document.querySelector("#detail-category").textContent = visual.category;
    document.querySelector("#detail-title").textContent = product.name;
    document.querySelector("#detail-description").textContent = product.description;
    document.querySelector("#detail-price").textContent = money(product);
    document.querySelector("#detail-sku").textContent = product.sku;
    document.querySelector("#detail-stock").textContent = product.stock > 0
      ? `${product.stock} ${product.stock === 1 ? "unidad disponible" : "unidades disponibles"}`
      : "Sin stock";
    const add = document.querySelector("#detail-add");
    add.disabled = product.stock < 1;
    add.textContent = product.stock > 0 ? "Agregar al carrito" : "Sin stock";
    add.onclick = () => document.dispatchEvent(new CustomEvent("cart:add", { detail: product }));
    detailLoading.hidden = true;
    detailContent.hidden = false;
    dialog.setAttribute("aria-labelledby", "detail-title");
  } catch {
    if (controller.signal.aborted) return;
    detailLoading.hidden = true;
    detailError.hidden = false;
    dialog.setAttribute("aria-labelledby", "detail-error-title");
  } finally {
    if (detailController === controller) dialog.setAttribute("aria-busy", "false");
  }
}

search.addEventListener("input", () => { if (!loading && errorState.hidden) renderProducts(); });
sort.addEventListener("change", () => { if (!loading && errorState.hidden) renderProducts(); });
refresh.addEventListener("click", loadCatalog);
document.querySelector("#retry").addEventListener("click", loadCatalog);
document.querySelector("#clear-search").addEventListener("click", () => {
  search.value = "";
  renderProducts();
  search.focus();
});
document.querySelector("#close-dialog").addEventListener("click", () => dialog.close());
document.querySelector("#retry-detail").addEventListener("click", () => openProduct(selectedId));
dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
dialog.addEventListener("close", () => {
  detailController?.abort();
  document.body.classList.remove("dialog-open");
});
loadCatalog();

document.addEventListener("catalog:refresh", loadCatalog);
