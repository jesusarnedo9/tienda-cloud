"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const images = require("../images.cjs");
const commit = "a".repeat(40);
const sourceUrl = "https://github.com/jesusarnedo9/tienda-cloud";

function fixture(t) {
  const parent = fs.realpathSync(os.tmpdir());
  const directory = fs.mkdtempSync(path.join(parent, "tienda-images-test-"));
  t.after(() => {
    const target = fs.realpathSync(directory);
    assert.equal(path.dirname(target), parent);
    assert.ok(path.basename(target).startsWith("tienda-images-test-"));
    fs.rmSync(target, { recursive: true });
  });
  const reports = path.join(directory, "reports");
  fs.mkdirSync(reports);
  for (const [index, service] of images.SERVICES.entries()) {
    const reference = service === "postgres" ? "postgres:17-alpine" : `tienda-cloud-ci-unit-1-${service}:ci`;
    const image = {
      Id: `sha256:${String(index + 1).repeat(64)}`, Os: "linux", Architecture: "amd64",
      RootFS: { Layers: [`sha256:${String(index + 5).repeat(64)}`] }, RepoTags: [reference],
      RepoDigests: service === "postgres" ? [`postgres@sha256:${"b".repeat(64)}`] : [],
      Config: { User: "10001", Env: ["EXAMPLE=1"], Cmd: ["application"], Labels: {
        "org.opencontainers.image.revision": commit, "org.opencontainers.image.source": sourceUrl,
      } },
    };
    fs.writeFileSync(path.join(directory, `${service}.inspect.json`), JSON.stringify([image]));
    fs.writeFileSync(path.join(directory, `${service}.reference.txt`), reference + "\n");
    // Estos bytes son un fixture del contrato de metadatos; no se ejecutan como imagen.
    fs.writeFileSync(path.join(directory, `${service}.tar.gz`), `archive fixture ${service}`);
    fs.writeFileSync(path.join(reports, `${service}.json`), JSON.stringify({ ArtifactType: "container_image", Metadata: { DiffIDs: image.RootFS.Layers, ImageConfig: { os: image.Os, architecture: image.Architecture, config: image.Config } }, Results: [{ Target: "packages", Vulnerabilities: [] }] }));
    fs.writeFileSync(path.join(reports, `${service}.cdx.json`), JSON.stringify({ bomFormat: "CycloneDX", components: [{ name: "fixture-package", version: "1" }] }));
  }
  return { directory, reports };
}
const read = file => JSON.parse(fs.readFileSync(file, "utf8"));
const write = (file, value) => fs.writeFileSync(file, JSON.stringify(value));

test("el lote registra las cuatro imagenes, commit y hashes", async t => {
  const { directory } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  const result = await images.verify(directory, commit, sourceUrl);
  assert.equal(result.images.length, 4);
  assert.equal(result.source_commit, commit);
  assert.match(result.images[3].official_reference, /^docker.io\/library\/postgres@sha256:/);
});

test("rechaza un lote de otro commit o repositorio", async t => {
  const { directory } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  await assert.rejects(images.verify(directory, "b".repeat(40), sourceUrl), /no corresponde/);
  await assert.rejects(images.verify(directory, commit, "https://github.com/other/project"), /no corresponde/);
});

test("rechaza un archivo cambiado despues de exportarlo", async t => {
  const { directory } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  fs.appendFileSync(path.join(directory, "catalog.tar.gz"), "changed");
  await assert.rejects(images.verify(directory, commit, sourceUrl), /Cambio el archivo/);
});

test("exige revision y origen OCI de la imagen", async t => {
  const { directory } = fixture(t);
  const file = path.join(directory, "orders.inspect.json");
  const inspected = read(file);
  inspected[0].Config.Labels["org.opencontainers.image.revision"] = "wrong";
  write(file, inspected);
  await assert.rejects(images.create(directory, commit, sourceUrl), /Revision incorrecta/);
});

test("HIGH queda informado y no se presenta como cero vulnerabilidades", async t => {
  const { directory, reports } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  write(path.join(reports, "web.json"), { ...read(path.join(reports, "web.json")), Results: [{ Vulnerabilities: [{ Severity: "HIGH" }] }] });
  const result = await images.gate(directory, reports, commit, sourceUrl);
  assert.equal(result.allowed, true);
  assert.equal(result.results.find(item => item.service === "web").counts.HIGH, 1);
});

test("CRITICAL bloquea incluso cuando no existe una correccion", async t => {
  const { directory, reports } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  write(path.join(reports, "postgres.json"), { ...read(path.join(reports, "postgres.json")), Results: [{ Vulnerabilities: [{ Severity: "CRITICAL", FixedVersion: "" }] }] });
  await assert.rejects(images.gate(directory, reports, commit, sourceUrl), /CRITICAL/);
  assert.equal(read(path.join(reports, "security.json")).allowed, false);
});

test("no interpreta la falta de un reporte como un resultado seguro", async t => {
  const { directory, reports } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  fs.unlinkSync(path.join(reports, "orders.json"));
  await assert.rejects(images.gate(directory, reports, commit, sourceUrl), /ENOENT/);
});

test("rechaza un inventario SBOM vacio", async t => {
  const { directory, reports } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  write(path.join(reports, "catalog.cdx.json"), { bomFormat: "CycloneDX", components: [] });
  await assert.rejects(images.gate(directory, reports, commit, sourceUrl), /Inventario incompleto/);
});

test("verifica contenido y configuracion aunque cambie el ID de almacenamiento del motor", async t => {
  const { directory } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  const loaded = path.join(directory, "loaded.json");
  const inspected = read(path.join(directory, "catalog.inspect.json"));
  inspected[0].Id = `sha256:${"f".repeat(64)}`;
  write(loaded, inspected);
  await images.verifyLoaded(directory, "catalog", loaded, commit, sourceUrl);
  inspected[0].Config.Cmd = ["changed-command"];
  write(loaded, inspected);
  await assert.rejects(images.verifyLoaded(directory, "catalog", loaded, commit, sourceUrl), /contenido cargado/);
});

test("el manifiesto final registra tres imagenes GHCR y PostgreSQL oficial por digest", async t => {
  const { directory, reports } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  const digests = path.join(directory, "digests"), output = path.join(directory, "release");
  fs.mkdirSync(digests);
  for (const service of ["catalog", "orders", "web"]) write(path.join(digests, `${service}.json`), [`ghcr.io/jesusarnedo9/tienda-cloud-${service}@sha256:${"d".repeat(64)}`]);
  const result = await images.release(directory, reports, digests, "jesusarnedo9/tienda-cloud", "12345", "1", output);
  assert.equal(Object.keys(result.images).length, 4);
  assert.match(result.images.catalog.tag, /-run-12345-1$/);
  assert.match(result.images.catalog.reference, /^ghcr.io\/.*@sha256:/);
  assert.match(result.images.postgres.reference, /^docker.io\/library\/postgres@sha256:/);
});

test("rechaza nombres de archivo que intentan salir de la carpeta del lote", async t => {
  const { directory } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  const file = path.join(directory, "images.json"), manifest = read(file);
  manifest.images[0].archive = "../catalog.tar.gz";
  write(file, manifest);
  await assert.rejects(images.verify(directory, commit, sourceUrl), /nombre del archivo/);
});

test("rechaza servicios duplicados o inesperados", async t => {
  const { directory } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  const file = path.join(directory, "images.json"), manifest = read(file);
  manifest.images[1] = { ...manifest.images[0] };
  write(file, manifest);
  await assert.rejects(images.verify(directory, commit, sourceUrl), /repetidos/);
});

function criticalReview(directory, reports) {
  const image = read(path.join(directory, "images.json")).images.find(item => item.service === "postgres");
  const report = read(path.join(reports, "postgres.json"));
  report.Results = [{ Target: "usr/local/bin/gosu", Type: "gobinary", Vulnerabilities: [{
    VulnerabilityID: "CVE-EXAMPLE", Severity: "CRITICAL", PkgName: "stdlib", InstalledVersion: "v1.24.6",
  }] }];
  write(path.join(reports, "postgres.json"), report);
  return { schema_version: 1, reviews: [{ status: "not_affected", service: "postgres",
    official_reference: image.official_reference, platform: image.platform, content_fingerprint: image.content_fingerprint,
    target: "usr/local/bin/gosu", type: "gobinary", vulnerability_id: "CVE-EXAMPLE", package: "stdlib", installed_version: "v1.24.6",
    expires_at: "2100-01-01T00:00:00Z", justification: "Evidencia de prueba: las funciones vulnerables no se enlazan en este binario especifico.",
    evidence: "security/review-example.md" }] };
}

test("conserva el hallazgo original al aplicar una revision acotada y vigente", async t => {
  const { directory, reports } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  const policy = criticalReview(directory, reports);
  const result = await images.gate(directory, reports, commit, sourceUrl, policy);
  const postgres = result.results.find(item => item.service === "postgres");
  assert.equal(postgres.counts.CRITICAL, 1);
  assert.equal(postgres.blocking_critical, 0);
  assert.equal(postgres.reviewed_findings.length, 1);
});

test("una revision no habilita otra imagen, plataforma, paquete, ruta o CVE", async t => {
  const { directory, reports } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  const policy = criticalReview(directory, reports);
  for (const [field, value] of Object.entries({ official_reference: "other", platform: "linux/arm64",
    content_fingerprint: "other", target: "other", type: "other", vulnerability_id: "other", package: "other", installed_version: "other" })) {
    const altered = structuredClone(policy);
    altered.reviews[0][field] = value;
    await assert.rejects(images.gate(directory, reports, commit, sourceUrl, altered), /CRITICAL/);
  }
});

test("una revision vencida vuelve a bloquear el hallazgo", async t => {
  const { directory, reports } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  const policy = criticalReview(directory, reports);
  policy.reviews[0].expires_at = "2000-01-01T00:00:00Z";
  await assert.rejects(images.gate(directory, reports, commit, sourceUrl, policy), /CRITICAL/);
});

test("rechaza el reporte de otra imagen aunque sea un JSON de Trivy valido", async t => {
  const { directory, reports } = fixture(t);
  await images.create(directory, commit, sourceUrl);
  write(path.join(reports, "web.json"), read(path.join(reports, "catalog.json")));
  await assert.rejects(images.gate(directory, reports, commit, sourceUrl), /otra imagen/);
});


test("normaliza solo el usuario por defecto, sin perder cambios de usuario", () => {
  const image = { Os: "linux", Architecture: "amd64", RootFS: { Layers: ["layer-one"] }, Config: { Cmd: ["postgres"] } };
  const original = images.fingerprint(image);
  image.Config.User = "";
  assert.equal(images.fingerprint(image), original);
  image.Config.User = null;
  assert.equal(images.fingerprint(image), original);
  image.Config.User = "10001:10001";
  assert.notEqual(images.fingerprint(image), original);
});

test("acepta el User vacio de Docker frente al campo omitido por Trivy y al volver a cargar", async t => {
  const { directory, reports } = fixture(t);
  const inspectFile = path.join(directory, "postgres.inspect.json");
  const inspected = read(inspectFile);
  inspected[0].Config.User = "";
  write(inspectFile, inspected);
  const reportFile = path.join(reports, "postgres.json");
  const report = read(reportFile);
  delete report.Metadata.ImageConfig.config.User;
  write(reportFile, report);
  await images.create(directory, commit, sourceUrl);
  const result = await images.gate(directory, reports, commit, sourceUrl);
  assert.equal(result.allowed, true);
  delete inspected[0].Config.User;
  write(inspectFile, inspected);
  await images.verifyLoaded(directory, "postgres", inspectFile, commit, sourceUrl);
  inspected[0].Config.User = "10001:10001";
  write(inspectFile, inspected);
  await assert.rejects(images.verifyLoaded(directory, "postgres", inspectFile, commit, sourceUrl), /contenido cargado/);
});
