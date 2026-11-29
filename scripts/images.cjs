"use strict";
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const SERVICES = ["catalog", "orders", "web", "postgres"];
const HEX = /^[a-f0-9]{64}$/;
const IMAGE_ID = /^sha256:[a-f0-9]{64}$/;
const COMMIT = /^[a-f0-9]{40}$/;
const SOURCE = /^https:\/\/github\.com\/[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/;
const SCANNER = "aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb";

function ensure(condition, message) { if (!condition) throw new Error(message); }
function read(file) { return JSON.parse(fs.readFileSync(file, "utf8")); }
function write(file, value) { fs.writeFileSync(file, JSON.stringify(value, null, 2) + "\n"); }
function stable(value) {
  if (Array.isArray(value)) return value.map(stable);
  if (value && typeof value === "object") return Object.fromEntries(Object.keys(value).sort().map(key => [key, stable(value[key])]));
  return value;
}
function fingerprint(image) {
  const fields = ["Env", "Cmd", "Entrypoint", "WorkingDir", "User", "Labels", "ExposedPorts", "Volumes", "StopSignal", "Healthcheck", "Shell", "OnBuild"];
  const config = Object.fromEntries(fields.map(key => [key, image.Config?.[key] ?? null]));
  // Docker puede agregar User: "" al inspeccionar una imagen sin USER.
  // OCI/Trivy omiten ese campo. Ambos indican el mismo usuario por defecto.
  if (config.User === "") config.User = null;
  const payload = { os: image.Os, architecture: image.Architecture, variant: image.Variant ?? null, layers: image.RootFS?.Layers, config };
  return crypto.createHash("sha256").update(JSON.stringify(stable(payload))).digest("hex");
}
async function hash(file) {
  const digest = crypto.createHash("sha256");
  for await (const chunk of fs.createReadStream(file)) digest.update(chunk);
  return digest.digest("hex");
}
function checkSource(commit, source) {
  ensure(COMMIT.test(commit), "El commit debe ser un SHA completo.");
  ensure(SOURCE.test(source), "El repositorio de origen no es valido.");
}
function checkImage(image, service, commit, source) {
  ensure(image && IMAGE_ID.test(image.Id), `Falta la identidad de ${service}.`);
  ensure(image.Os === "linux" && ["amd64", "arm64"].includes(image.Architecture), `Plataforma no admitida en ${service}.`);
  ensure(Array.isArray(image.RootFS?.Layers) && image.RootFS.Layers.length > 0, `Faltan las capas de ${service}.`);
  if (service !== "postgres") {
    ensure(image.Config?.Labels?.["org.opencontainers.image.revision"] === commit, `Revision incorrecta en ${service}.`);
    ensure(image.Config?.Labels?.["org.opencontainers.image.source"] === source, `Origen incorrecto en ${service}.`);
  }
}
async function create(directory, commit, source) {
  checkSource(commit, source);
  const images = [];
  for (const service of SERVICES) {
    const inspected = read(path.join(directory, `${service}.inspect.json`));
    ensure(Array.isArray(inspected) && inspected.length === 1, `Inspeccion invalida de ${service}.`);
    const image = inspected[0];
    checkImage(image, service, commit, source);
    const reference = fs.readFileSync(path.join(directory, `${service}.reference.txt`), "utf8").trim();
    ensure(image.RepoTags?.includes(reference), `La referencia de ${service} no coincide con la imagen exportada.`);
    const record = {
      service, archive: `${service}.tar.gz`, archive_sha256: await hash(path.join(directory, `${service}.tar.gz`)),
      local_reference: reference, image_id: image.Id, content_fingerprint: fingerprint(image),
      platform: `${image.Os}/${image.Architecture}`,
    };
    if (service === "postgres") {
      const official = image.RepoDigests?.find(value => /^(docker\.io\/library\/)?postgres@sha256:[a-f0-9]{64}$/.test(value));
      ensure(official, "PostgreSQL debe tener un digest de su imagen oficial.");
      record.official_reference = official.startsWith("postgres@") ? `docker.io/library/${official}` : official;
    }
    images.push(record);
  }
  const manifest = { schema_version: 1, source_commit: commit, source_url: source, created_at: new Date().toISOString(), images };
  write(path.join(directory, "images.json"), manifest);
  return manifest;
}
async function verify(directory, commit, source) {
  checkSource(commit, source);
  const manifest = read(path.join(directory, "images.json"));
  ensure(manifest.schema_version === 1 && manifest.source_commit === commit && manifest.source_url === source, "El lote de imagenes no corresponde a este commit y repositorio.");
  ensure(Array.isArray(manifest.images) && manifest.images.length === SERVICES.length, "El lote debe contener las cuatro imagenes de ejecucion.");
  ensure(new Set(manifest.images.map(image => image.service)).size === SERVICES.length, "Hay servicios repetidos.");
  for (const image of manifest.images) {
    ensure(SERVICES.includes(image.service), "El lote contiene un servicio inesperado.");
    ensure(image.archive === `${image.service}.tar.gz`, "El nombre del archivo de imagen no es valido.");
    ensure(HEX.test(image.archive_sha256) && HEX.test(image.content_fingerprint) && IMAGE_ID.test(image.image_id), `Metadatos invalidos de ${image.service}.`);
    ensure(["linux/amd64", "linux/arm64"].includes(image.platform), "Plataforma no admitida.");
    if (image.service === "postgres") {
      ensure(/^docker\.io\/library\/postgres@sha256:[a-f0-9]{64}$/.test(image.official_reference), "Referencia oficial de PostgreSQL invalida.");
      ensure(/^postgres:[0-9]+-alpine$/.test(image.local_reference), "Referencia local de PostgreSQL invalida.");
    } else {
      ensure(new RegExp(`^tienda-cloud-ci-[a-z0-9-]+-${image.service}:ci$`).test(image.local_reference), "La imagen no tiene una referencia exclusiva de CI.");
    }
    ensure(await hash(path.join(directory, image.archive)) === image.archive_sha256, `Cambio el archivo de ${image.service}.`);
  }
  return manifest;
}
function reviewedFinding(policy, image, target, finding) {
  return policy.reviews.find(review =>
    review.status === "not_affected" && review.service === image.service &&
    review.official_reference === image.official_reference && review.platform === image.platform &&
    review.content_fingerprint === image.content_fingerprint && review.target === target.Target &&
    review.type === target.Type && review.vulnerability_id === finding.VulnerabilityID &&
    review.package === finding.PkgName && review.installed_version === finding.InstalledVersion &&
    Number.isFinite(Date.parse(review.expires_at)) && Date.parse(review.expires_at) > Date.now() &&
    typeof review.justification === "string" && review.justification.length >= 50 &&
    typeof review.evidence === "string" && review.evidence.length > 0
  );
}
async function gate(directory, reports, commit, source, policy = read(path.join(__dirname, "../security/reviews.json"))) {
  ensure(policy.schema_version === 1 && Array.isArray(policy.reviews), "Politica de revisiones invalida.");
  const manifest = await verify(directory, commit, source);
  const results = [];
  for (const image of manifest.images) {
    const reportFile = path.join(reports, `${image.service}.json`);
    const report = read(reportFile);
    ensure(report.ArtifactType === "container_image" && Array.isArray(report.Results) && report.Results.length > 0, `Reporte incompleto de ${image.service}.`);
    const config = report.Metadata?.ImageConfig;
    ensure(config && fingerprint({ Os: config.os, Architecture: config.architecture, Variant: config.variant,
      RootFS: { Layers: report.Metadata.DiffIDs }, Config: config.config }) === image.content_fingerprint,
      `El reporte de ${image.service} pertenece a otra imagen.`);
    const counts = { UNKNOWN: 0, LOW: 0, MEDIUM: 0, HIGH: 0, CRITICAL: 0 };
    const reviewed = [];
    for (const target of report.Results) {
      for (const finding of target.Vulnerabilities ?? []) {
        const severity = String(finding.Severity ?? "UNKNOWN").toUpperCase();
        ensure(Object.hasOwn(counts, severity), "Severidad desconocida en el reporte.");
        counts[severity] += 1;
        if (severity === "CRITICAL") {
          const review = reviewedFinding(policy, image, target, finding);
          if (review) reviewed.push({ vulnerability_id: finding.VulnerabilityID, target: target.Target,
            status: review.status, justification: review.justification, evidence: review.evidence,
            expires_at: review.expires_at });
        }
      }
    }
    const sbomFile = path.join(reports, `${image.service}.cdx.json`);
    const sbom = read(sbomFile);
    ensure(sbom.bomFormat === "CycloneDX" && Array.isArray(sbom.components) && sbom.components.length > 0, `Inventario incompleto de ${image.service}.`);
    results.push({ service: image.service, archive_sha256: image.archive_sha256, counts,
      blocking_critical: counts.CRITICAL - reviewed.length, reviewed_findings: reviewed,
      report_sha256: await hash(reportFile), sbom_sha256: await hash(sbomFile) });
  }
  const allowed = results.every(result => result.blocking_critical === 0);
  const decision = { schema_version: 1, source_commit: commit, source_url: source, scanner: SCANNER,
    blocking_severity: "CRITICAL", allowed, scanned_at: new Date().toISOString(), results };
  write(path.join(reports, "security.json"), decision);
  const rows = results.map(result => `| ${result.service} | ${result.counts.CRITICAL} | ${result.reviewed_findings.length} | ${result.blocking_critical} | ${result.counts.HIGH} | ${result.counts.MEDIUM} | ${result.counts.LOW} | ${result.counts.UNKNOWN} |`);
  fs.writeFileSync(path.join(reports, "summary.md"), ["# Seguridad de las imagenes", "", "| Imagen | Critical detectados | Revisados no afectados | Critical bloqueantes | High | Medium | Low | Unknown |", "| --- | --- | --- | --- | --- | --- | --- | --- | --- |", ...rows, "", `Publicacion: **${allowed ? "permitida" : "bloqueada"}**. Se bloquea cualquier CRITICAL sin una revision vigente y especifica que demuestre que no aplica, incluso sin correccion disponible.`, "", "Las otras severidades y todos los hallazgos originales permanecen en los reportes. Este resultado no certifica ausencia de vulnerabilidades.", "", ...results.flatMap(result => result.reviewed_findings.map(review => `- ${result.service}: ${review.vulnerability_id}, ${review.status}. ${review.justification} Evidencia: ${review.evidence}. Revision hasta ${review.expires_at}.`)), ""].join("\n"));
  ensure(allowed, "Hay vulnerabilidades CRITICAL: publicacion bloqueada.");
  return decision;
}
async function verifyLoaded(directory, service, inspectFile, commit, source) {
  const manifest = await verify(directory, commit, source);
  const record = manifest.images.find(image => image.service === service);
  ensure(record, "Servicio no reconocido.");
  const inspected = read(inspectFile);
  ensure(Array.isArray(inspected) && inspected.length === 1, "Inspeccion invalida.");
  checkImage(inspected[0], service, commit, source);
  ensure(fingerprint(inspected[0]) === record.content_fingerprint, `El contenido cargado de ${service} no coincide con el que se probo.`);
  return record;
}
async function release(directory, reports, digests, repository, runId, attempt, output) {
  ensure(/^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/.test(repository), "Repositorio de destino invalido.");
  ensure(/^[0-9]+$/.test(runId) && /^[0-9]+$/.test(attempt), "Ejecucion de destino invalida.");
  const source = `https://github.com/${repository}`;
  const manifest = read(path.join(directory, "images.json"));
  await gate(directory, reports, manifest.source_commit, source);
  const tag = `sha-${manifest.source_commit}-run-${runId}-${attempt}`;
  const images = {};
  for (const image of manifest.images) {
    if (image.service === "postgres") {
      images.postgres = { reference: image.official_reference, platform: image.platform };
      continue;
    }
    const name = `ghcr.io/${repository.toLowerCase()}-${image.service}`;
    const references = read(path.join(digests, `${image.service}.json`));
    const reference = references.find(value => value.startsWith(`${name}@sha256:`));
    ensure(reference && /^sha256:[a-f0-9]{64}$/.test(reference.split("@")[1]), `Falta el digest publicado de ${image.service}.`);
    images[image.service] = { reference, tag: `${name}:${tag}`, platform: image.platform, archive_sha256: image.archive_sha256 };
  }
  const result = { schema_version: 1, source_commit: manifest.source_commit, source_url: source,
    github_run_id: runId, github_run_attempt: attempt, published_at: new Date().toISOString(), images };
  fs.mkdirSync(output, { recursive: true });
  write(path.join(output, "release.json"), result);
  fs.writeFileSync(path.join(output, "summary.md"), ["# Imagenes publicadas", "", `Commit: ${result.source_commit}`, "", ...Object.entries(images).map(([service, image]) => `- **${service}**: \`${image.reference}\``), ""].join("\n"));
  return result;
}

module.exports = { create, verify, gate, verifyLoaded, release, fingerprint, SERVICES };
if (require.main === module) {
  const [command, ...args] = process.argv.slice(2);
  const commands = { create, verify, gate, loaded: verifyLoaded, release };
  (async () => {
    ensure(commands[command], "Uso: node scripts/images.cjs {create|verify|gate|loaded|release} ...");
    await commands[command](...args);
    console.log(`${command}: correcto`);
  })().catch(error => { console.error(error.message); process.exitCode = 1; });
}
