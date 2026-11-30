"use strict";
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "..");
const file = process.argv[2] ?? path.join(root, "output/kubernetes/rendered.yaml");
const yaml = fs.readFileSync(file, "utf8");
const gitops = process.argv[3] === "gitops";
const release = JSON.parse(fs.readFileSync(path.join(root, "deploy/releases/450f9e5.json"), "utf8"));
function ensure(condition, message) { if (!condition) throw new Error(message); }
try {
  ensure(/^[a-f0-9]{40}$/.test(release.source_commit), "La release no identifica su commit.");
  const services = ["catalog", "orders", "web", "postgres"];
  ensure(Object.keys(release.images).sort().join() === [...services].sort().join(), "La release debe identificar las cuatro imagenes.");
  const references = services.map(service => {
    const image = release.images[service];
    ensure(image.platform === "linux/amd64", "Este laboratorio usa Linux/amd64.");
    const repository = service === "postgres" ? "docker.io/library/postgres" : `ghcr.io/jesusarnedo9/tienda-cloud-${service}`;
    ensure(image.reference.startsWith(repository + "@") && /@sha256:[a-f0-9]{64}$/.test(image.reference), `Referencia invalida de ${service}.`);
    return image.reference;
  });
  // Kustomize produce el YAML canonico; Kubeconform valida despues su estructura.
  const images = [...yaml.matchAll(/^[ \t]+(?:-[ \t]+)?image:[ \t]+([^ \t\r\n]+)[ \t]*$/gm)].map(match => match[1]);
  ensure(images.length === (gitops ? 3 : 5), "La cantidad de imagenes no corresponde al alcance del overlay.");
  for (const [index, service] of services.entries()) {
    ensure(images.filter(image => image === references[index]).length === (service === "postgres" ? (gitops ? 0 : 2) : 1), `Las referencias de ${service} no coinciden con la release.`);
  }
  ensure(!/^kind: Secret[ \t]*$/m.test(yaml), "Las credenciales deben generarse fuera de los manifiestos versionados.");
  if (gitops) {
    const observed = yaml.split(/^---[ \t]*$/m).filter(part => part.trim()).map(part => {
      const kind = part.match(/^kind: ([^\r\n]+)$/m)?.[1];
      const name = part.match(/^  name: ([^\r\n]+)$/m)?.[1];
      ensure(/^  namespace: tienda-cloud$/m.test(part), "GitOps encontro un recurso fuera de tienda-cloud.");
      return `${kind}/${kind === "ConfigMap" ? name?.replace(/-[a-z0-9]{10}$/, "") : name}`;
    }).sort();
    const expected = ["ConfigMap/app-config", "ConfigMap/web-nginx", "Service/catalog", "Service/orders", "Service/web",
      "Deployment/catalog", "Deployment/orders", "Deployment/web", "Ingress/tienda"].sort();
    ensure(observed.join() === expected.join(), "GitOps debe contener exactamente los nueve recursos de aplicacion.");
  }
  console.log(`Referencias Kubernetes verificadas para ${release.source_commit}.`);
} catch (error) { console.error(error.message); process.exitCode = 1; }
