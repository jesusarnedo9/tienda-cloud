# Esta etapa solo se construye al ejecutar las pruebas de la web.
FROM node:24-alpine AS test
WORKDIR /app
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY web/tests/ ./tests/
USER node
CMD ["npm", "test"]

FROM nginx/nginx-unprivileged:1.30.8-alpine-slim@sha256:04c98c78c1de60ddeada00d7d2207dcd146ecd07b61b9941c9a5799cfb258d28 AS runtime
ARG VCS_REF=local
ARG SOURCE_URL=https://github.com/jesusarnedo9/tienda-cloud
LABEL org.opencontainers.image.source="$SOURCE_URL" \
      org.opencontainers.image.revision="$VCS_REF"

COPY web/nginx/default.conf /etc/nginx/conf.d/default.conf
COPY web/src/ /usr/share/nginx/html/

EXPOSE 8080
